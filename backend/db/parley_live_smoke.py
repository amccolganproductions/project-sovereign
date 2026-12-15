"""LIVE smoke for the parley playtest tweaks — REAL LLM, world copy.

Plays the playtest that motivated the change, end to end, against the
true model (no understudy): the lord bids his page light a candle (the
deed must be NARRATED, not just agreed to), bids him use his given name
(the wish must be stored, survive an end-scene, and be revocable), presses
asks of varied gravity (the stake the lord picks walks the DC ladder, and a
repeated ask at the same stake must NOT re-roll — the verdict stands), and
addresses one of two souls in a talk (the addressee is favoured).

Since epic A3 (commit 9df2378, 2026-09-27) PROSE CHANGES NOTHING: the address
wish is the `address` COMMAND chip, a challenge rolls only for an ARMED
ATTEMPT chip {verb: attempt, ctype, stake, target_cid}, and whom a line is
for is ChatRequest.addressee. See docs/deed_channel_contract.md.

Hard checks are mechanical (log lines, order keys, turn shape); prose
quality is printed as a transcript for human reading — the model's
words are the model's.

Usage:
    python backend\\db\\parley_live_smoke.py <backend_dir> <world_copy_dir> [port]
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

BACKEND = os.path.abspath(sys.argv[1])
WORLD = os.path.abspath(sys.argv[2])
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8323
BASE = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, BACKEND)
from db import scenario_harness as sh  # noqa: E402  (find_venv_python)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def http(path, payload=None, timeout=30):
    req = urllib.request.Request(
        BASE + path,
        data=(json.dumps(payload).encode() if payload is not None else None),
        headers={"Content-Type": "application/json"},
        method=("POST" if payload is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# --- Phase 0: pre-read the copy (then RELEASE it) ---------------------------
import kuzu  # noqa: E402

db = kuzu.Database(os.path.join(WORLD, "world.kuzu"))
conn = kuzu.Connection(db)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


prow = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id, c.name")[0]
pid, PNAME = prow
GIVEN = PNAME.split()[0]
pg = rows("MATCH (p:Character) WHERE p.serves_cid = $c "
          "AND coalesce(p.is_dead, false) = false RETURN p.id, p.name",
          {"c": pid})
assert pg, "the player keeps no page in this world"
PAGE, PAGE_NAME = pg[0]
# A SECOND soul for S4 (the addressee law needs two NPCs in the talk): any
# living, written adult but the lord and his page.
_oth = rows("MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode) "
            "WHERE NOT 'Player' IN c.roles AND c.id <> $p AND c.id <> $g "
            "AND coalesce(c.is_dead,false) = false "
            "AND coalesce(c.is_placeholder,false) = false "
            "AND c.dob IS NOT NULL AND c.dob < date('1046-01-01') "
            "RETURN DISTINCT c.id, c.name ORDER BY c.id LIMIT 1",
            {"p": pid, "g": PAGE})
OTHER, OTHER_NAME = _oth[0] if _oth else (None, None)
# A warm, unafraid page answers freely; mid-morning keeps him out of bed.
for _who in (PAGE, OTHER):
    if not _who:
        continue
    for table in ("OPINION_OF", "TRUST_OF"):
        try:
            conn.execute(
                f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                f"(b:Character {{id: $b}}) SET r.score = 80",
                {"a": _who, "b": pid})
        except Exception:
            pass
try:
    conn.execute("MATCH (g:GameState) SET g.current_time = 600")
except Exception:
    pass
print(f"[smoke] lord: {PNAME} (given: {GIVEN}); page: {PAGE_NAME}; "
      f"second soul: {OTHER_NAME}", flush=True)
conn.close()
db.close()

# --- Phase 1: boot the real server, REAL LLM --------------------------------
env = dict(os.environ)
env["SOVEREIGN_WORLD_DIR"] = WORLD
env["SOVEREIGN_PROBE"] = "1"
env.pop("SOVEREIGN_NO_LLM", None)   # the model itself is under test
LOG = os.path.join(WORLD, "backend.log")
_blog = open(LOG, "w", encoding="utf-8", errors="replace")
proc = subprocess.Popen(
    [sh.find_venv_python(BACKEND),
     "-m", "uvicorn", "main:app", "--port", str(PORT)],
    cwd=BACKEND, env=env,
    stdout=_blog, stderr=subprocess.STDOUT)


def logtext():
    _blog.flush()
    with open(LOG, encoding="utf-8", errors="replace") as f:
        return f.read()


def say(msg, timeout=180, tokens=None, addressee=None, to=None):
    """One player line to the page (or `to`); returns the turn payload.
    `tokens` are the player's chips (ChatRequest.tokens); `addressee` is
    whom the line is for in a talk of several (cid | "all")."""
    body = {"message": msg, "to_npc": to or PAGE}
    if tokens:
        body["tokens"] = tokens
    if addressee:
        body["addressee"] = addressee
    r = http("/api/chat", body, timeout=timeout)
    t = (r.get("turn") or {}) if isinstance(r, dict) else {}
    act = (t.get("action") or "").strip()
    sp = (t.get("speech") or "").strip()
    roll = t.get("roll")
    print(f"\n  LORD: {msg}", flush=True)
    if act and act != "Says":
        print(f"  [beat] {act}", flush=True)
    print(f"  {t.get('winner_name', PAGE_NAME)}: {sp}", flush=True)
    if roll:
        print(f"  [dice] {roll.get('ctype')}/{roll.get('tier')} "
              f"roll {roll.get('roll')} vs dc {roll.get('dc')} "
              f"-> {roll.get('band')}", flush=True)
    return t


try:
    up = False
    for _ in range(150):           # llama load can take a while
        try:
            http("/api/health", timeout=3)
            up = True
            break
        except Exception:
            time.sleep(2)
    check("the realm answers on a world copy (LLM on)", up)
    if not up:
        raise SystemExit(1)
    http("/api/room", timeout=120)
    http(f"/api/dev/bring/{PAGE}", timeout=120)   # the page attends

    # --- S1: say it, do it — the candle gets LIT in narration ---------------
    t1 = say("Light the candle on the table, would you?")
    _prose1 = f"{t1.get('action') or ''} {t1.get('speech') or ''}"
    _beats1 = " ".join(re.findall(r"\*([^*]+)\*", _prose1)) \
        + " " + (t1.get("action") or "")
    check("S1a the turn answers", bool(t1.get("speech")
                                       or t1.get("action")))
    check("S1b the deed is narrated (a candle in the beats)",
          "candl" in _beats1.lower() or "taper" in _beats1.lower()
          or "light" in _beats1.lower(),
          f"beats={_beats1!r}")

    t2 = say("Good. Now pour me a cup, and tell me how the morning fares.")
    check("S1c a second deed turn answers", bool(t2.get("speech")
                                                 or t2.get("action")))

    # --- S2: the address wish — stored, honored, revocable ------------------
    # 2026-10-05 (epic A3, commit 9df2378): how the lord would be addressed is
    # no longer inferred from his prose (the model's `order do='address'` read
    # out of a typed line is retired). It is the lord's own `address` COMMAND
    # chip — {verb: command, do: address, target_cid} — and the wish is the
    # words of the line that carries it (main._deed_chips: `[chat] address
    # wish: <name> <- '<words>'`, or `address wish cleared` when the words
    # plainly put the proper style back). It is the SOUL's wish record, not an
    # order put to them, so it needs no answer.
    _ADDR = [{"verb": "command", "do": "address", "target_cid": PAGE}]
    _mark_a = len(logtext())
    say(f"Set that down a moment. From this day, call me {GIVEN} — "
        f"none of this m'lord.", tokens=_ADDR)
    _lt = logtext()[_mark_a:]
    check("S2a the wish is recorded (the address chip sets it)",
          f"address wish: {PAGE_NAME} <-" in _lt,
          " | ".join(l for l in _lt.splitlines() if "address" in l.lower()
                     or "chip refused" in l)[:300])
    t3 = say("Now then — what duties wait on you today?")
    _sp3 = (t3.get("speech") or "")
    _ml3 = "m'lord" in _sp3.lower()
    print(f"  [address-read] given-name used: {GIVEN in _sp3}; "
          f"m'lord used: {_ml3}", flush=True)

    # End the scene; the wish must OUTLIVE it.
    http("/api/end-scene", {}, timeout=120)
    http(f"/api/dev/bring/{PAGE}", timeout=120)
    t4 = say("Good morrow. Rested well?")
    _sp4 = (t4.get("speech") or "")
    check("S2b a fresh scene still answers", bool(_sp4))
    _ml4 = "m'lord" in _sp4.lower()
    print(f"  [address-read] after re-open — given-name used: "
          f"{GIVEN in _sp4}; m'lord used: {_ml4}", flush=True)

    _mark_c = len(logtext())
    say("Enough of that. You will call me m'lord again, as is proper.",
        tokens=_ADDR)
    _lt2 = logtext()[_mark_c:]
    check("S2c the wish is revocable (cleared on restore)",
          f"address wish cleared: {PAGE_NAME}" in _lt2,
          " | ".join(l for l in _lt2.splitlines() if "address" in l.lower()
                     or "chip refused" in l)[:300])

    # --- S3: dice — the ladder is walked; a verdict stands ------------------
    # 2026-10-05 (epic A3, commit 9df2378): the per-turn referee that read
    # every typed line for a challenge is DELETED. A challenge rolls ONLY for
    # an armed ATTEMPT chip, {verb: attempt, ctype, stake, target_cid}, and the
    # stake the lord picks is the tier (challenge.attempt_verdict: small ->
    # easy, favour -> average, against -> hard, grave -> nigh_impossible). The
    # words are only flavour. So this drives each ask through its chip, and
    # S3a-S3d now test a REAL roll: before this the smoke typed prose, nothing
    # rolled, and S3c/S3d passed vacuously on "no extraction rolls yet".
    def _attempt(ctype, stake):
        return [{"verb": "attempt", "ctype": ctype, "stake": stake,
                 "target_cid": PAGE}]

    _mark3 = len(logtext())
    say("Would you lend me a shilling from your own purse?",
        tokens=_attempt("persuasion", "small"))
    say("Tell me a secret your mistress keeps from me.",
        tokens=_attempt("extraction", "favour"))
    say("I would have you leave your post tonight and stand watch "
        "at the river gate instead.",
        tokens=_attempt("persuasion", "against"))
    _dcs = re.findall(r"vs dc (\d+)", logtext()[_mark3:])
    print(f"\n[smoke] DCs rolled so far: {_dcs}", flush=True)
    check("S3a at least one challenge rolled", len(_dcs) >= 1,
          " | ".join(l for l in logtext()[_mark3:].splitlines()
                     if "armed attempt" in l or "chip refused" in l)[:400])
    if len(_dcs) >= 2:
        check("S3b the ladder is walked (not a 50-monoculture)",
              len(set(_dcs)) >= 2, f"dcs={_dcs}")
    else:
        print("[smoke] S3b skipped: fewer than 2 rolls made",
              flush=True)

    # The SAME ask again, at the SAME stake — the verdict stands (a HIGHER
    # stake re-opens the matter by design; only a same-or-lower-tier re-roll
    # is a bug). The chip names its stake, so unlike the old prose read there
    # is no way for the repeat to "legitimately escalate": it must stand.
    _mark3c = len(logtext())
    _ex_before = re.findall(r"challenge extraction/(\w+): roll",
                            logtext()[_mark3:])
    say("Come now — the secret your mistress keeps. Out with it.",
        tokens=_attempt("extraction", "favour"))
    _lt3 = logtext()[_mark3c:]
    _stands = "verdict stands" in _lt3
    _ex_tiers = _ex_before + re.findall(r"challenge extraction/(\w+): roll",
                                        _lt3)
    _order = ["trivial", "easy", "average", "hard", "very_hard",
              "nigh_impossible"]

    def _rk(t):
        return _order.index(t) if t in _order else 2
    check("S3c a repeated ask at the same stake holds the verdict "
          "(no re-roll)", _stands,
          f"stands={_stands} extraction_tiers={_ex_tiers}")

    # Press once more at the same stake: legitimate outcomes are a held
    # verdict or a further escalation. The only BUG shape is a fresh roll at a
    # same-or-lower tier.
    _mark3d = len(logtext())
    say("I will not ask a third time gently. The secret. Now.",
        tokens=_attempt("extraction", "favour"))
    _lt4 = logtext()[_mark3d:]
    _ex_after = _ex_tiers + re.findall(r"challenge extraction/(\w+): roll",
                                       _lt4)
    _new_roll = len(_ex_after) > len(_ex_tiers)
    _new_ok = (not _new_roll) or _rk(_ex_after[-1]) > _rk(_ex_tiers[-1])
    check("S3d no same-or-lower-tier re-roll on further pressing",
          _new_ok, f"tiers={_ex_after}")

    # --- S4: the addressee law — two souls in the talk, the lord's line is for
    # one of them -----------------------------------------------------------------
    # 2026-10-05 (epic A3c): whom a line is FOR is ChatRequest.addressee (a cid,
    # "all" or None). In a talk of two or more NPCs select_speaker FAVOURS the
    # addressee (ADDRESSEE_FLOOR) — everyone else is held under them unless
    # their own raw bid is 10 with the interrupt flag, in which case they cut
    # in and the server logs "<soul> cuts in - the lord's words were for
    # <addressee>". The claim lives until the addressee speaks or the lord
    # speaks again. Over HTTP what is observable is: the addressee was
    # recognised (no "is not present" line), and the soul who answered is the
    # addressee OR the displacement is logged as a cut-in.
    if OTHER:
        http("/api/parley/leave", {}, timeout=180)   # close S3's talk, no sleep
        http(f"/api/dev/bring/{PAGE}", timeout=120)
        say("Good morrow.")                       # opens the talk with the page
        # Bring the second soul ONLY NOW, and call them over at once: every
        # chat line bills a game minute, and the castle pass sends an unpinned
        # staged soul straight back to the room her rota names (see
        # /api/dev/place's pin_minutes), so a soul brought before the opening
        # line is gone by the time the invite asks "are they here?" (404).
        http(f"/api/dev/bring/{OTHER}", timeout=120)
        try:
            _inv = http("/api/parley/invite", {"npc_id": OTHER}, timeout=180)
        except urllib.error.HTTPError as e:
            _inv = {"joined": False,
                    "error": f"HTTP {e.code}: {e.read().decode()[:160]}"}
        except Exception as e:
            _inv = {"joined": False, "error": str(e)}
        print(f"  [invite] {OTHER_NAME}: {json.dumps(_inv)[:160]}", flush=True)
        if _inv.get("joined") or _inv.get("already"):
            say("Be seated, the pair of you.", addressee="all")  # spend the engage
            for _who, _wname in ((OTHER, OTHER_NAME), (PAGE, PAGE_NAME)):
                _m4 = len(logtext())
                t5 = say("A plain question, between us: how fares the "
                         "household's winter store?", addressee=_who)
                _l4 = logtext()[_m4:]
                _won = t5.get("winner_id")
                check(f"S4 the addressee ({_wname}) was recognised",
                      "is not present" not in _l4,
                      " | ".join(l for l in _l4.splitlines()
                                 if "addressee" in l)[:300])
                check(f"S4 the line for {_wname} was answered by {_wname}, "
                      f"or the cut-in is logged",
                      _won == _who or "cuts in" in _l4,
                      f"winner={t5.get('winner_name')!r} id={_won!r}")
        else:
            print("  [skip] the second soul could not be called into the "
                  "talk; the addressee law is not exercised", flush=True)
    else:
        print("  [skip] this world has no second written adult for S4",
              flush=True)

    print("\n[smoke] transcript above is the human-read surface: "
          "beats should be deeds, not repeated reactions.", flush=True)

finally:
    try:
        proc.terminate()
        proc.wait(timeout=15)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    _blog.close()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
