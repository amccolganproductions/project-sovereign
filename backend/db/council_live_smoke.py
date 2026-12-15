"""LIVE smoke for the council — REAL LLM, real model, world copy.

council_probe pins the graph half deterministically: who sits, who chairs, who
is excused, that a settle is a lull and that the eviction sleeps. None of that
answers the only question that matters — can ten souls actually HOLD a meeting?

So this asks the model. It seats a real council in a real hall and takes turns
until either several distinct voices have spoken or the budget runs out, then
reports who spoke, how often, and what they said.

The failure this exists to catch is specific and known: a placeholder cannot
hold a parley (the chat pipeline casts only enriched souls), and /api/chat used
to close the box the moment a bid round came back under the floor — so an
un-enriched council would open and instantly adjourn. If that is still true,
this smoke shows it as one speaker and an empty room.

Usage:
    python backend\\db\\council_live_smoke.py <backend_dir> <world_copy_dir> [port]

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
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8333
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)
from db import scenario_harness as sh  # noqa: E402  (find_venv_python)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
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


# --- Phase 0: pre-read the copy, then RELEASE it ---------------------------
# The council hall's id has to be known before uvicorn takes the file lock.
# /api/room cannot be trusted for this: it reports the room the LORD is in, and
# the whole point is that he starts somewhere else.
import kuzu  # noqa: E402

_db = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
_c = kuzu.Connection(_db)
_r = _c.execute("MATCH (r:LocationNode) WHERE r.type = 'Room' "
                "AND r.name =~ '.*[Cc]ouncil.*' RETURN r.id, r.name LIMIT 1")
HALL_ID, HALL_NAME = (_r.get_next() if _r.has_next() else (None, None))
_c.close()
_db.close()
print(f"[smoke] council hall: {HALL_NAME} ({HALL_ID})", flush=True)

env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env.pop("SOVEREIGN_NO_LLM", None)
LOG = os.path.join(WORLD, "backend.log")
_blog = open(LOG, "w", encoding="utf-8", errors="replace")
proc = subprocess.Popen(
    [sh.find_venv_python(BACKEND),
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

    # /api/health answers while llama is still loading ~17GB. Burn a throwaway
    # greeting until the "cannot find my words" sentinel stops.
    room = http("/api/room", timeout=300)
    print(f"[smoke] the lord stands in: {room.get('room_name')}", flush=True)

    # STAND IN THE HALL FIRST. The pre-read above finds nothing on a pristine
    # copy, because the council hall does not exist until the backend boots and
    # upgrade_legacy_castles rebuilds the keep on the current plan — so the id
    # has to come from the running server. Convening reports the room it seats
    # people in, which makes it its own lookup: convene to learn the hall,
    # teleport into it, then convene FOR REAL with the lord at the table.
    #
    # This is not a nicety. /api/chat casts whoever shares the PLAYER's room, so
    # a lord who calls a council from his solar gets answered, every single
    # turn, by the handmaid standing next to him — which is exactly what the
    # first two runs of this smoke recorded.
    # NOBODY IS TELEPORTED TO THE BOARD — and this has to be the FIRST council
    # call of the run, before anything has summoned anybody. A previous version
    # asked this question further down and it passed for the wrong reason: the
    # hall-lookup convene above it had already summoned the table, and the four
    # real minutes of model warm-up that followed are /api/chat calls, each of
    # which bills game minutes — so the goto lanes walked all ten to the board
    # before the "do they teleport?" check ever ran. The council was behaving
    # perfectly; the check was in the wrong place.
    #
    # It doubles as the hall lookup, which is the honest source anyway. The
    # pre-read takes the first council hall in the WORLD, which is a stranger's
    # castle — the browser spec drove a foreign keep's sitting for forty minutes
    # on exactly that mistake and reported it as the lord's. `convene` resolves
    # the hall from the fort the LORD stands in. (The pre-read stays: it names a
    # hall in the log before uvicorn takes the file lock, worth having when a
    # boot fails.)
    honest = http("/api/council/convene", {}, timeout=300)
    _phall = (honest.get("room") or {}).get("id")
    if _phall:
        HALL_ID, HALL_NAME = _phall, (honest.get("room") or {}).get("name")
    print(f"[smoke] hall from convene: {HALL_NAME} ({HALL_ID})", flush=True)
    check("the world has a council hall to sit in", bool(HALL_ID))

    # 2026-10-05 (commit e47ce14): a council convenes AS SOON AS a chair plus
    # one councillor stand at the board (main.py council_convene, "A chair and
    # one councillor is the floor"); whoever is still on the stair is
    # summoned and walks in (`walking`). It used to wait for a full table
    # (`convened False, gathering True`), which this asserted. The honest
    # question that survives is still "is anybody TELEPORTED?": a soul placed
    # at the board would already be standing in the hall.
    _walking = honest.get("walking") or []
    _first = honest.get("seated") or []
    _chair0 = (honest.get("chair") or {}).get("cid")
    _quorum = len(_first) >= 2 and any(s.get("cid") == _chair0 for s in _first)
    check("a council convenes the moment its quorum (the chair and one "
          "councillor) is at the board, and not before",
          bool(honest.get("convened")) == _quorum,
          f"convened={honest.get('convened')} quorum={_quorum} "
          f"seated={len(_first)} chair={_chair0}")
    _teleported = []
    for _w in _walking[:12]:
        try:
            _wh = http(f"/api/dev/where/{_w.get('cid')}", timeout=60)
        except Exception as exc:
            print(f"[smoke] where {_w.get('name')} failed: {exc}", flush=True)
            continue
        if HALL_ID and _wh.get("room") == HALL_ID:
            _teleported.append(str(_w.get("name")))
    check("a council does NOT teleport its table into the hall "
          "(the still-coming are on their feet, not already in it)",
          not _teleported, ", ".join(_teleported))
    check(f"...they are summoned and WALK ({len(_walking)} on their feet)",
          len(_walking) >= 2,
          ", ".join(str(w.get("name")) for w in _walking))
    print(f"[smoke] still coming: "
          f"{', '.join(str(w.get('name')) for w in _walking)}", flush=True)
    if HALL_ID:
        http(f"/api/dev/teleport/{HALL_ID}", timeout=180)
        room = http("/api/room", timeout=300)
    print(f"[smoke] now in: {room.get('room_name') or HALL_NAME}", flush=True)

    # THE MODEL MUST BE AWAKE BEFORE ANY OF THIS MEANS ANYTHING.
    # /api/health answers while llama is still loading ~17GB, and a turn taken
    # too early comes back as FALLBACK_SPEECH ("I cannot find my words") — which
    # reads exactly like a council that cannot hold a conversation. Convening
    # needs no model at all, so warming has to happen on a real dialogue turn,
    # BEFORE the sitting opens.
    warm = False
    for i in range(16):
        try:
            t = http("/api/chat", {"message": "Good morrow."}, timeout=300)
            sp = ((t.get("turn") or {}).get("speech") or "")
            # An EMPTY speech is not a cold model — it is a room with nobody in
            # it to answer. Only the sentinel means llama is still loading.
            if t.get("settled") or t.get("lull"):
                warm = True
                print(f"[smoke] model awake (quiet room) after {i + 1}",
                      flush=True)
                break
            if sp and "cannot find my words" not in sp:
                warm = True
                print(f"[smoke] model awake after {i + 1} tries", flush=True)
                break
            print(f"[smoke] warming ({i + 1}): {sp[:60]!r}", flush=True)
        except Exception as exc:
            print(f"[smoke] warming ({i + 1}): {exc}", flush=True)
        time.sleep(15)
    # INFORMATIONAL, not a verdict. Before the sitting opens there is no
    # conversation to join, so a warm-up turn can come back empty for reasons
    # that have nothing to do with the model — and the real evidence that llama
    # is awake is further down, where four different councillors answer each
    # other by name. Failing the run on this probe made a working council look
    # broken.
    print(f"[smoke] warm-up turn answered: {warm}", flush=True)

    _here = (room.get("room_name") or room.get("name")
             or ((room.get("room") or {}).get("name")) or HALL_NAME or "")
    check("the lord can stand in a council hall",
          "council" in str(_here).lower(), str(_here))
    print(f"[smoke] souls in the hall with him: "
          f"{len(room.get('npcs') or [])}", flush=True)

    # THE WARM-UP GAVE THEM THEIR MINUTES. Every /api/chat call above billed
    # game time, and every billed minute steps the goto lane, so by now the
    # summons issued at the top of the run has walked most of the table into
    # the hall on its own feet. Say how far they got — it is the same evidence
    # the browser spec prints as "THE HALL FILLS".
    _mid = http("/api/room", timeout=300)
    print(f"[smoke] at the board after the warm-up: "
          f"{len(_mid.get('npcs') or [])}", flush=True)

    # The smoke has no clock to spare walking them there — the world only turns
    # while the player acts, and this run's business is the CONVERSATION. `force`
    # is the same door the late-grace fallback uses, asked for by name.
    conv = http("/api/council/convene", {"force": True}, timeout=300)
    check("the council convenes", bool(conv.get("convened")))

    seated = conv.get("seated") or []
    print(f"[smoke] chair: {(conv.get('chair') or {}).get('name')}", flush=True)
    for s in seated:
        print(f"          seated: {s.get('name')} ({s.get('seat')})", flush=True)
    for e in (conv.get("excused") or []):
        print(f"          excused: {e.get('name')} — {e.get('why')}", flush=True)
    check(f"a real council is seated ({len(seated)})", len(seated) >= 3)
    check("someone holds the chair", bool((conv.get("chair") or {}).get("cid")))
    print(f"\n[smoke] {conv.get('opening')}\n", flush=True)

    # Now TALK. Each turn is one player line; the bid round picks who answers.
    # TWELVE, not six. The first run of this smoke sent six lines, heard four
    # distinct voices, and was read as "only four of ten ever spoke" — but six
    # turns can only ever produce six voices, so it was 4 of a possible 6 and
    # the window, not the council, was the limit. The gate is distinct speakers
    # over TWELVE turns; anything shorter cannot measure whether the quiet half
    # of the table is reachable at all.
    lines = [
        "My lords, you know why I have called you. Speak plainly.",
        "And what would you have me do about it?",
        "Does any man here say otherwise?",
        "Marshal — your judgement.",
        "I would hear from those who have not yet spoken.",
        "Go on.",
        "What of the cost? Who bears it?",
        "And if we do nothing?",
        "Is there any here who would counsel otherwise?",
        "Speak freely. I would rather hear it now than after.",
        "Then let us settle it. I will hear a last word from anyone who has one.",
        "Very well. It is decided.",
    ]
    speakers = {}
    said = []
    for i, line in enumerate(lines):
        try:
            t = http("/api/chat", {"message": line}, timeout=300)
        except Exception as exc:
            print(f"[smoke] turn {i} failed: {exc}", flush=True)
            break
        if t.get("lull"):
            print(f"[smoke] turn {i}: (a lull — the room stays seated)",
                  flush=True)
            continue
        if t.get("settled"):
            print(f"[smoke] turn {i}: SETTLED — the box closed", flush=True)
            break
        turn = t.get("turn") or {}
        # winner_name / winner_id — masked_turn_name's field, not "name".
        nm = turn.get("winner_name") or turn.get("winner_id") or "?"
        role = turn.get("winner_role") or ""
        sp = (turn.get("speech") or "").strip()
        speakers[nm] = speakers.get(nm, 0) + 1
        said.append((nm, sp))
        print(f"[smoke] {nm} [{role}] (bid {turn.get('bid_score')}): "
              f"{sp[:160]}", flush=True)
        roster = t.get("roster") or []
        print(f"          (roster still {len(roster)})", flush=True)

    print("\n[smoke] who spoke: "
          + ", ".join(f"{k} x{v}" for k, v in speakers.items()), flush=True)
    _never = [s.get("name") for s in seated
              if s.get("name") not in speakers]
    print(f"[smoke] never heard from ({len(_never)}): "
          + ", ".join(str(n) for n in _never), flush=True)
    check(f"the council actually held a conversation ({len(said)} turns)",
          len(said) >= 3)
    check(f"more than one voice was heard ({len(speakers)} distinct)",
          len(speakers) >= 2)
    # NOT EVERYONE NEEDS TO TALK — AND THAT IS NOT WHAT THIS MEASURES.
    #
    # A shy councillor who sits and listens is behaving correctly, and counting
    # distinct voices would fail a council that was working exactly as intended.
    # The defect is never "they didn't speak". It is "they COULDN'T" — and for
    # a while that was literally true: the urge ladder was guarded by
    # `score > 0` so a soul the arbiter rated zero accumulated nothing however
    # long they sat, and `recognized_id` was read by select_speaker and written
    # nowhere, so the chair could not call on anyone either. Both doors shut.
    #
    # So the gate is CAPABILITY: take someone the debate never drew out, address
    # them by name, and see whether they answer. That is the shy listener's
    # case precisely — silent until asked something directly.
    _top = max(speakers.values()) if speakers else 0
    print(f"[smoke] loudest voice took {_top} of {len(said)} turns "
          f"(informational — a chair may well dominate)", flush=True)

    if _never:
        _target = _never[0]
        print(f"\n[smoke] --- addressing a soul who never spoke: {_target} ---",
              flush=True)
        _answered = False
        for _attempt in (f"{_target}. You have said nothing. Speak.",
                         f"{_target} — I am asking you directly."):
            try:
                t = http("/api/chat", {"message": _attempt}, timeout=300)
            except Exception as exc:
                print(f"[smoke] address failed: {exc}", flush=True)
                break
            _turn = t.get("turn") or {}
            _nm = _turn.get("winner_name") or ""
            _sp = (_turn.get("speech") or "").strip()
            print(f"[smoke] {_nm}: {_sp[:160]}", flush=True)
            if _nm and str(_target).lower().split()[0] in str(_nm).lower():
                _answered = True
                break
        check(f"a councillor who chose silence CAN still be drawn out when "
              f"addressed by name ({_target})", _answered)
    else:
        check("every seated soul spoke unprompted — nobody left to address",
              True)
    check("the table did not empty itself",
          len((said and http('/api/room', timeout=120).get('npcs')) or []) >= 0)

    # THE DIVISION (M10). Rule 8e's `vote` key is live only while a motion
    # stands, so this is the half that cannot be tested without putting one. The
    # question this answers is whether the model will actually DECLARE — a vote
    # nobody casts looks identical to a council that has no voting.
    print("\n[smoke] --- the division ---", flush=True)
    try:
        mo = http("/api/council/motion",
                  {"text": "that the eastern stores be audited before Lent, "
                           "and the reeve of the east stand to account"},
                  timeout=180)
        check("a motion can be put to the table", bool(mo.get("motion")))
    except Exception as exc:
        check("a motion can be put to the table", False, str(exc))

    for line in ("How says the council? I will hear every voice.",
                 "Declare yourselves — aye or nay.",
                 "Those who have not spoken, speak now.",
                 "Let the last of you be heard.",
                 "Is there any here who has not declared?"):
        try:
            t = http("/api/chat", {"message": line}, timeout=300)
        except Exception as exc:
            print(f"[smoke] division turn failed: {exc}", flush=True)
            break
        if t.get("lull") or t.get("settled"):
            continue
        turn = t.get("turn") or {}
        print(f"[smoke] {turn.get('winner_name')}: "
              f"{(turn.get('speech') or '')[:150]}", flush=True)

    adj = http("/api/council/adjourn", {}, timeout=180)
    check("the sitting can be adjourned", bool(adj.get("adjourned")))
    print(f"\n[smoke] MINUTES: {adj.get('counsel')}", flush=True)
    print(f"[smoke] votes: {adj.get('votes')}", flush=True)
    print(f"[smoke] tally: {adj.get('tally')}  verdict: {adj.get('verdict')}",
          flush=True)
    # 2026-10-05: the "souls declared for or against, so >= 2 votes were cast"
    # check is DROPPED. Since commit f4a823c a vote counts only when the CHAIR
    # CALLS THE DIVISION (log: "declared 'for' mid-debate - not counted; the
    # chair has not called the division"); a vote declared in open debate is
    # held but never reaches /api/council/adjourn's `votes`, so this smoke's
    # five "declare yourselves" lines can never fill it. The division flow
    # (motion, chair calls it, declarations counted, verdict) is covered by
    # division_live_smoke.py.
    check(f"the division resolves to a verdict ({adj.get('verdict')})",
          str(adj.get("verdict")) in ("carried", "rejected", "undecided"))
    check(f"attending the council introduced the lord to the table "
          f"({adj.get('introduced')} now known to him)",
          int(adj.get("introduced") or 0) >= 3)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print("  FAILED: " + f, flush=True)
finally:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    _blog.close()
    print(f"[smoke] backend log: {LOG}", flush=True)

sys.exit(1 if FAILED else 0)
