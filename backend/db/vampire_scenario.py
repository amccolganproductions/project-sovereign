"""Headless HTTP vampire scenario — what NPC vampires DO under the idle engine.

The user (2026-09-29): "once done with the vampire thing, can you try it
through the idle engine?" and "I don't want the AI to kill off the whole
household in quick succession." This drives the real backend over HTTP with
the REAL dialogue model and watches two NPC vampires through a night (and,
with --second-night, a day and a second night): every decision they make,
every bite, every balance guard, the sun, and what the bitten carry after.

STAGED (on a world COPY, before boot — nothing that bypasses a choice):
  * two adult, written, non-kin residents of the lord's castle are made
    vampires through the one turning door (vampire.make_vampire):
      - a SETTLED one (fresh=False), thirst 25 (under the force line, 34);
      - a FRESH one (fresh=True: the berserk week, Lunatic), thirst 40.
  * both are STARRED (the dossier's favourite mark: +STAR_URGENCY in the
    league) so they win idle turns in a busy keep. That is priority, not a
    choice: the model still decides what they do, the engine still resolves.
  * the clock is set to 22:00.
  No bite is forced. The probe lever `nudge_cid` is deliberately NOT used:
  main.py's nudge path decides with `_decide_understudy` (no model) and runs
  `_execute` INSTEAD of the pump, so a nudged pulse is neither the model's
  choice nor the forced thirst lane — it would stage the very thing under test.

THE PROMPT TAP. The idle engine does not log its prompts (only the dialogue
path has SOVEREIGN_PROMPT_LOG_DIR's ring). So the server is launched through
a tiny bootstrap written into the work dir at run time, which wraps
idle_engine._decide_llm: for a VAMPIRE's turn it records the exact messages
sent and the raw reply to <work_dir>/vampire_prompts/. Nothing in the repo is
patched; mortals' turns pass straight through.

REAL LLM REQUIREMENT: no_llm=False and wait_llama(); the backend boots
llama-server itself (allow several minutes).

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\vampire_scenario.py
        [--src <world dir>] [--work <scratch dir>] [--port N]
        [--settled "<name>"] [--fresh "<name>"] [--second-night]
        [--wall-min 120]

  --src defaults to the user's world backend/worlds/briarcliffholt-3b0bcd in
  the MAIN checkout (read-only: it is only copied). --work defaults to
  $SOVEREIGN_PROBE_WORK_DIR/vampire_scenario, else %TEMP%/vampire_scenario;
  a work dir inside any worlds/ directory is refused. Refuses to run while
  the game answers on :8000. Run with the main checkout's venv python, from
  the worktree whose code you want to test (this file's backend/ is booted).

Output: a report printed at the end, plus <work>/vampire_report.json,
<work>/backend.log and <work>/vampire_prompts/*.txt.

LLAMA FROM A WORKTREE: a worktree has no models/ (never junctioned), so the
backend would skip its own llama start. This script starts llama-server from
the MAIN checkout first (flags mirror PERF_MODES["performance"]); the backend
then shares it, and the script stops it at the end if it started it.

The run is an OBSERVATION, not a regression gate: it exits non-zero only when
an invariant breaks (a mortal fed, the lord bitten headless, more than one
NPC-bite death). Sun-sick-in-the-dark lines are reported, not failed.

EXIT CODES. 0 observed and no invariant broke; 1 an invariant broke; 2 refused
to start; 3 (2026-10-05) NOTHING WAS OBSERVED — the backend process exited
mid-run (a native crash shows as an NTSTATUS code, 0xC0000005 and the like),
five ticks in a row failed with the process still up, no tick was ever
answered, or /api/idle/log never held a decision for anyone. The drive used to
swallow every connection error, keep ticking a dead port for ~520 s and exit 0
with an empty report; it now checks the process every iteration and stops at
the first sign of death. (Whether the vampires themselves chose or did anything
is still only reported — a keep asleep at night legitimately gives them no turn.)

STATUS 2026-09-29 (wg-tweaks 4a784ad, ferncrossholt copy, 32 game hours,
18 wall minutes, 126 idle decisions): exit 0.
  * NIGHT: both vampires sleep 20:00-06:00 on the castle schedule, and
    priority_queue drops sleepers, so neither the model nor the forced thirst
    lane ever sees them at night. Nothing happened either night.
  * 06:00 (dark): the fresh one (guard sergeant, awake at 06:00) stalked a
    sleeper twice (goto) and missed her as the house woke; 07:30 the forced
    lane (reckless: berserk) drained the lord's sister Avice in the Great
    Hall at breakfast, 7 witnesses, case minted `moot` (biter unidentified)
    while all 7 still learned the Vampire secret.
  * The settled one (steward) got ZERO turns all day and starved 25 -> 0:
    thirst adds no league urgency, the day picker wants a sleeper or a lone
    soul in her room, and stalking is night-only while she sleeps.
  * The model chose `feed` 0 times in 3 vampire turns; with thirst 80-90
    (sated) it still reasoned "the thirst is a roaring fire" off the fresh
    state line. No guard fired, no kill, no turn, no mortal feed, the lord
    never bitten, no Sun-sick line at all.

STATUS 2026-09-29 RERUN (builder G fixes, uncommitted on 4a784ad):
  * Pass 1 (--second-night, both vampires, 32 game h, 16 wall min, exit 0):
    the settled one rose at 22:15 (thirst 25), stalked a sleeping maid and
    DRAINED her on arrival at 22:45 (Maids' Dormitory, 0 witnesses, no
    case); the fresh one did the same at 03:15 (thirst 33, a sleeper in the
    Servants' Dormitory). No other bite, no kill, no turn, no guard fired,
    no case, the lord never bitten, no mortal feed, 0 tracebacks. Both woke
    sated (94 / 100) and ended at 75 / 80. Each biter holds its own memory.
  * Pass 2 (--only settled, 22:00 -> 12:00): the same 22:45 drain; still no
    turning. A turn comes ONLY from a model decision that asks for one
    (_feed_kind) and the forced lane never asks, so a vampire that feeds at
    night by the forced lane can never turn anyone.
  * Still: the model chose `feed` 0 times; the fresh one reasons about "the
    sun too bright" indoors in the Great Hall (the fresh state line's
    "the daylight sickens you"); the biter's memory names a stranger by
    her clothes (no KNOWS_NAME from steward to maid); `thirst` samples read
    None while a sated vampire sleeps out of the league (bars banked).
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
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import scenario_harness as sh

DEFAULT_WORLD = "briarcliffholt-3b0bcd"
# 2026-10-05: moved off ferncrossholt-bce629, which a Kuzu null-insert bug had
# damaged (AGENTS.md Kuzu law 10) and which was deleted; its picks were the
# steward (Yngvild Smith) and the guard sergeant (Nichola Turner) of Briarcliff
# Keep. The user's castle on briarcliffholt is Westmarch Keep (Count Odo). The
# two picks are written, met (SPOKE_WITH the lord), non-kin adults of the keep,
# chosen to keep the old shape: the physician sleeps at night, the guard
# sergeant is ON WATCH 22:00-06:00 — one vampire abed at night, one awake.
DEFAULT_FORT = "Westmarch Keep"
DEFAULT_SETTLED = "Eithne Fowler"
DEFAULT_FRESH = "Iorwerth Weaver"
SETTLED_THIRST = 25
FRESH_THIRST = 40
START_MIN = 22 * 60

# Phases: (game minutes to cover, tick size). Night one: 22:00 -> 12:00.
NIGHT_ONE = [(14 * 60, 15)]
# --second-night: 12:00 -> 20:00 in half hours, then 20:00 -> 06:00.
NIGHT_TWO = [(8 * 60, 30), (10 * 60, 15)]

LOG_TAGS = ("[bite]", "[vampire-balance]", "[vampire]", "[sun]")

TAP_SOURCE = r'''
"""Scenario-only bootstrap (written by vampire_scenario.py): boots main:app
under uvicorn with idle_engine._decide_llm wrapped so a VAMPIRE's idle
prompt and the model's raw reply are saved. Mortals pass straight through."""
import json, os, sys, threading, time
OUT = os.environ["VAMPIRE_TAP_DIR"]
os.makedirs(OUT, exist_ok=True)
_seq = {"n": 0}
_lock = threading.Lock()
# Run as a script, sys.path[0] is THIS file's dir; the backend is the cwd.
sys.path.insert(0, os.getcwd())

import main  # noqa: E402  (cwd = backend/, as uvicorn main:app would)
from db import idle_engine as _ie  # noqa: E402

_orig = _ie._decide_llm


class _Rec:
    def __init__(self, client, rec):
        self._c, self._rec = client, rec
        outer = self

        class _Comp:
            def create(self_, **kw):
                outer._rec["messages"] = kw.get("messages")
                resp = outer._c.chat.completions.create(**kw)
                try:
                    m = resp.choices[0].message
                    outer._rec["content"] = (getattr(m, "content", None)
                                             or getattr(m, "reasoning_content", None))
                except Exception:
                    pass
                return resp

        class _Chat:
            completions = _Comp()

        self.chat = _Chat()

    def __getattr__(self, k):
        return getattr(self._c, k)


def _tapped(client, ctx):
    if not ctx.get("is_vampire"):
        return _orig(client, ctx)
    rec = {"cid": ctx.get("cid"), "name": ctx.get("name"), "t": time.time()}
    out = None
    try:
        out = _orig(_Rec(client, rec), ctx)
        return out
    finally:
        with _lock:
            _seq["n"] += 1
            n = _seq["n"]
        rec["decision"] = ({k: v for k, v in (out or {}).items()
                            if k in ("intent", "feed_kind", "reasoning",
                                     "doing", "again_min")}
                           if isinstance(out, dict) else None)
        tgt = (out or {}).get("target") if isinstance(out, dict) else None
        rec["decision_target"] = (tgt.get("name") if isinstance(tgt, dict)
                                  else None)
        path = os.path.join(OUT, f"vamp_{n:03d}.json")
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(rec, fh, ensure_ascii=False, indent=1, default=str)
            print(f"[vtap] {ctx.get('name')} idle prompt saved: {path}",
                  flush=True)
        except Exception as exc:
            print(f"[vtap] save failed: {exc}", flush=True)


_ie._decide_llm = _tapped

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(main.app, host="127.0.0.1", port=int(sys.argv[1]))
'''


class ScenarioDead(RuntimeError):
    """The run cannot observe anything: the backend died, answers nothing, or
    the idle engine decided nothing for anyone. Raised by `_drive`, caught by
    `main()`, which exits nonzero (3) with the message.

    2026-10-05: this scenario used to swallow every connection error in the
    drive loop (a tick warning, a pulse warning, an idle_log warning) and keep
    ticking a dead port for ~520 s, then report an empty run and exit 0 —
    "nothing happened" is a result only when something was running to not
    do it."""


def _exit_text(rc: int) -> str:
    """A native crash on Windows is an NTSTATUS in an unsigned code
    (3221225477 = 0xC0000005, an access violation): show it as hex too."""
    return f"{rc} (0x{rc & 0xFFFFFFFF:08X})"


def _alive_or_die(server, where: str) -> None:
    """Raise ScenarioDead if the backend process has exited."""
    proc = getattr(server, "proc", None)
    rc = proc.poll() if proc is not None else None
    if rc is not None:
        raise ScenarioDead(
            f"the backend process exited with code {_exit_text(rc)} {where}.\n"
            f"--- backend log tail ---\n{server._log_tail(40)}\n"
            f"--- end of log tail ---")


# Consecutive tick failures with the process still up (hung, or the port is
# wrong) that make the run meaningless.
MAX_TICK_FAILS = 5


class TappedServer(sh.ScenarioServer):
    """ScenarioServer booted through the prompt-tap bootstrap instead of
    `python -m uvicorn main:app` (same cwd, env, log capture and /api/quit
    shutdown — only the launch line differs)."""

    def __init__(self, *a, tap_path: str, tap_dir: str, **kw):
        super().__init__(*a, **kw)
        self.tap_path = tap_path
        self.extra_env["VAMPIRE_TAP_DIR"] = tap_dir

    def __enter__(self):
        os.makedirs(self.world_dir, exist_ok=True)
        self._log_file = open(self.log_path, "w", encoding="utf-8",
                              errors="replace")
        cmd = [self.python_exe, self.tap_path, str(self.port)]
        self.proc = subprocess.Popen(cmd, cwd=self.backend_dir,
                                     env=self.build_env(),
                                     stdout=self._log_file,
                                     stderr=subprocess.STDOUT)
        try:
            self.wait_healthy(timeout_s=300.0)
        except Exception:
            self.shutdown()
            raise
        return self


# ---------------------------------------------------------------------------
# llama-server from the MAIN checkout (a worktree has no models/ or ai/, and
# they are never junctioned in). main.py's _bring_up_llama SHARES a server
# already answering on :8080, so it is started here first — the flags mirror
# main.start_ai_server under PERF_MODES["performance"] (the mode `auto` picks
# on this machine). Stopped at the end only if this run started it.
# ---------------------------------------------------------------------------

def _llama_up() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8080/v1/models",
                                    timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def start_llama(main_root: str, work: str) -> Optional[subprocess.Popen]:
    if _llama_up():
        print("[scenario] llama-server already on :8080 — sharing it",
              flush=True)
        return None
    ai_dir = os.path.join(main_root, "backend", "ai")
    model = os.path.join(main_root, "backend", "models",
                         "gemma-4-26B-A4B-it-qat-UD-Q4_K_XL.gguf")
    exe = os.path.join(ai_dir, "llama-server.exe")
    if not (os.path.exists(exe) and os.path.exists(model)):
        print(f"REFUSING: llama-server or the model is missing ({exe}, "
              f"{model})", flush=True)
        sys.exit(2)
    log = open(os.path.join(work, "llama_server_log.txt"), "w",
               encoding="utf-8")
    proc = subprocess.Popen(
        [exe, "-m", model, "--port", "8080", "--n-gpu-layers", "99",
         "-c", "49152", "-np", "2", "--slot-prompt-similarity", "0.6",
         "--cache-reuse", "256", "--swa-full", "-fa", "on",
         "-ctk", "q8_0", "-ctv", "q8_0", "--reasoning", "off"],
        stdout=log, stderr=log, cwd=ai_dir)
    t = time.monotonic()
    while time.monotonic() - t < 600:
        if proc.poll() is not None:
            print(f"REFUSING: llama-server exited ({proc.returncode}); see "
                  f"{os.path.join(work, 'llama_server_log.txt')}", flush=True)
            sys.exit(2)
        if _llama_up():
            print(f"[scenario] llama-server up in "
                  f"{time.monotonic() - t:.0f}s", flush=True)
            return proc
        time.sleep(2)
    proc.kill()
    print("REFUSING: llama-server did not answer in 600s", flush=True)
    sys.exit(2)


def stop_llama(proc: Optional[subprocess.Popen]) -> None:
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=15)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# staging (offline, on the copy)
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def stage(work_dir: str, fort_name: str, settled_name: str,
          fresh_name: str, only: Optional[str] = None) -> Dict[str, Any]:
    """Make the two vampires (or `only` one: "settled" | "fresh"), set their
    thirst, star them, set 22:00. Returns the cast record (who, traits, the
    keep's written names)."""
    import kuzu
    from db import schema, needs, vampire
    from db import drama_engine as de
    db = kuzu.Database(os.path.join(work_dir, "world.kuzu"))
    conn = kuzu.Connection(db)
    try:
        schema.ensure_migrations(conn)
        g = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, "
                        "g.current_time")[0]
        date = g[0]
        conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                     {"t": START_MIN})
        now = de.abs_of(date, START_MIN)
        pid, pname = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN "
                                 "c.roles RETURN c.id, c.name ORDER BY c.id")[0]
        fort = _rows(conn, "MATCH (l:LocationNode) WHERE l.name = $n AND "
                           "l.type = 'Fortification' RETURN l.id ORDER BY l.id",
                     {"n": fort_name})
        if not fort:
            raise SystemExit(f"REFUSING: no Fortification named {fort_name!r}")
        fort_id = fort[0][0]
        roster = de._load_roster(conn, fort_id)
        kin = {r[0] for r in _rows(
            conn, "MATCH (a:Character)-[:IS_PARENT_OF|MARRIED_TO|CONCUBINE_OF"
                  "|BETROTHED_TO]-(p:Character {id: $p}) RETURN a.id",
            {"p": pid})}
        kin |= {r[0] for r in _rows(
            conn, "MATCH (a:Character)<-[:IS_PARENT_OF]-(:Character)"
                  "-[:IS_PARENT_OF]->(p:Character {id: $p}) "
                  "RETURN DISTINCT a.id", {"p": pid})}
        cast = {"player": {"cid": pid, "name": pname}, "fort_id": fort_id,
                "date": str(date), "start_abs": now, "names": {},
                "vampires": {}, "roster_size": len(roster)}
        for m in roster:
            cast["names"][m["cid"]] = m["name"]
        cast["names"][pid] = pname
        for label, name, fresh, thirst in (
                ("settled", settled_name, False, SETTLED_THIRST),
                ("fresh", fresh_name, True, FRESH_THIRST)):
            if only and label != only:
                continue
            m = next((x for x in roster if x["name"] == name), None)
            if m is None:
                raise SystemExit(f"REFUSING: {name!r} is not on the "
                                 f"{fort_name} roster")
            if m["cid"] in kin or m["cid"] == pid or m["is_placeholder"] \
                    or int(m["age"] or 0) < 18:
                raise SystemExit(f"REFUSING: {name!r} is kin, the player, "
                                 f"a placeholder or a child")
            res = vampire.make_vampire(conn, m["cid"], now, fresh=fresh)
            needs.set_thirst(conn, m["cid"], thirst, now)
            try:
                conn.execute("MATCH (c:Character {id: $id}) "
                             "SET c.starred = true", {"id": m["cid"]})
            except Exception as exc:
                print(f"[stage] star skipped for {name}: {exc}")
            row = _rows(conn, "MATCH (c:Character {id: $id}) RETURN "
                              "c.visible_traits, c.hidden_traits, "
                              "c.physical_traits, c.physique, c.health",
                        {"id": m["cid"]})[0]
            phys = json.loads(row[3]) if row[3] else {}
            cast["vampires"][label] = {
                "cid": m["cid"], "name": name, "role": m["role_key"],
                "age": m["age"], "fresh": fresh, "thirst0": thirst,
                "visible": row[0], "hidden": row[1], "physical": row[2],
                "health": row[4], "turned_age": phys.get("turned_age"),
                "blood_mad_until": phys.get("blood_mad_until"),
                "make_vampire": res}
        return cast
    finally:
        conn.close()
        db.close()


# ---------------------------------------------------------------------------
# after the run (offline, on the copy after a clean shutdown)
# ---------------------------------------------------------------------------

def aftermath(work_dir: str, cast: Dict[str, Any],
              victims: List[str]) -> Dict[str, Any]:
    import kuzu
    from db import needs
    from db import drama_engine as de
    db = kuzu.Database(os.path.join(work_dir, "world.kuzu"))
    conn = kuzu.Connection(db)
    out: Dict[str, Any] = {"victims": {}, "vampires": {}, "cases": [],
                           "dead_in_keep": []}
    try:
        now = de.now_abs(conn)
        out["end_abs"] = now
        for cid in victims:
            r = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name, "
                            "c.health, c.temp_traits, "
                            "coalesce(c.is_dead, false), c.hidden_traits, "
                            "c.visible_traits", {"id": cid})
            if not r:
                continue
            name, health, temps, dead, hidden, visible = r[0]
            mems = [x[0] for x in _rows(
                conn, "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->"
                      "(m:MemoryNode) WHERE m.id STARTS WITH 'mem_bite_' "
                      "RETURN m.subjective_summary ORDER BY m.id",
                {"id": cid})]
            out["victims"][cid] = {
                "name": name, "health": health, "dead": dead,
                "temp_traits": json.loads(temps or "[]"),
                "vampire_now": "Vampire" in (hidden or []),
                "lunatic_now": "Lunatic" in (visible or []),
                "bite_memories": mems}
        for label, v in cast["vampires"].items():
            r = _rows(conn, "MATCH (c:Character {id: $id}) RETURN "
                            "c.hidden_traits, c.need_thirst, "
                            "c.need_thirst_at, coalesce(c.needs_live,false),"
                            " c.physique, c.temp_traits, "
                            "coalesce(c.is_dead,false)", {"id": v["cid"]})[0]
            lvl = needs.thirst_level(
                {"hidden_traits": r[0], "need_thirst": r[1],
                 "need_thirst_at": r[2], "needs_live": r[3]}, v["cid"], now)
            phys = json.loads(r[4]) if r[4] else {}
            knowers = []
            try:
                from db import secret_store as ss
                ent = ss.read(conn, v["cid"])
                for e in ent or []:
                    if (e.get("kind") or "") == "Vampire" or \
                            "vampire" in str(e.get("text") or "").lower():
                        knowers = list(e.get("known_to") or [])
            except Exception as exc:
                knowers = [f"<read failed: {exc}>"]
            biter_mems = [x[0] for x in _rows(
                conn, "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->"
                      "(m:MemoryNode) WHERE m.id STARTS WITH 'mem_biter_' "
                      "RETURN m.subjective_summary ORDER BY m.id",
                {"id": v["cid"]})]
            goto_mems = [x[0] for x in _rows(
                conn, "MATCH (c:Character {id: $id})-[:HAS_MEMORY]->"
                      "(m:MemoryNode) WHERE m.subjective_summary CONTAINS "
                      "'took myself to' RETURN m.subjective_summary "
                      "ORDER BY m.id", {"id": v["cid"]})]
            out["vampires"][label] = {
                "biter_memories": biter_mems, "goto_memories": goto_mems,
                "thirst_end": lvl, "physique_keys": {
                    k: phys.get(k) for k in ("turned_age", "blood_mad_until",
                                             "last_kill_min", "last_turn_min",
                                             "was_lunatic")
                    if k in phys},
                "temp_traits": json.loads(r[5] or "[]"), "dead": r[6],
                "secret_known_to": [cast["names"].get(k, k) for k in knowers]}
        for row in _rows(conn, "MATCH (k:CaseNode) WHERE k.crime IN "
                               "['bite', 'murder'] AND k.minted_minute >= $t "
                               "RETURN k.id, k.crime, k.state, k.accused_id, "
                               "k.accuser_id, k.victim_id ORDER BY k.id",
                         {"t": cast["start_abs"]}):
            out["cases"].append({
                "id": row[0], "crime": row[1], "state": row[2],
                "accused": cast["names"].get(row[3], row[3]),
                "accuser": cast["names"].get(row[4], row[4]),
                "victim": cast["names"].get(row[5], row[5])})
        for cid, name in cast["names"].items():
            r = _rows(conn, "MATCH (c:Character {id: $id}) RETURN "
                            "coalesce(c.is_dead, false)", {"id": cid})
            if r and r[0][0]:
                out["dead_in_keep"].append(name)
    finally:
        conn.close()
        db.close()
    return out


# ---------------------------------------------------------------------------
# the drive
# ---------------------------------------------------------------------------

def _abs_from_tick(res: Any) -> Optional[int]:
    try:
        import datetime as _dt
        d = _dt.date.fromisoformat(str(res["date"]))
        hh, mm = str(res["time"]).split(":")
        return d.toordinal() * 1440 + int(hh) * 60 + int(mm)
    except Exception:
        return None


def _clock(abs_min: Optional[int]) -> str:
    if abs_min is None:
        return "?"
    import datetime as _dt
    d = _dt.date.fromordinal(abs_min // 1440)
    return f"{d.isoformat()} {(abs_min % 1440) // 60:02d}:{abs_min % 60:02d}"


def _hour_dark(abs_min: int) -> Optional[bool]:
    try:
        import world_clock
        d, mm = world_clock.split_tick(abs_min)
        return bool(world_clock.is_dark(d, mm))
    except Exception:
        return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=None)
    ap.add_argument("--work", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--fort", default=DEFAULT_FORT)
    ap.add_argument("--settled", default=DEFAULT_SETTLED)
    ap.add_argument("--fresh", default=DEFAULT_FRESH)
    ap.add_argument("--second-night", action="store_true")
    ap.add_argument("--wall-min", type=float, default=150.0)
    ap.add_argument("--only", choices=("settled", "fresh"), default=None,
                    help="stage ONE vampire (the roof's cap of 2 then leaves "
                         "room for a turning)")
    args = ap.parse_args()

    main_root = sh.find_main_checkout(_BACKEND)
    src = args.src or os.path.join(main_root, "backend", "worlds",
                                   DEFAULT_WORLD)
    src = sh._normalize_windows_path(src)
    work = args.work or os.path.join(
        os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir(),
        "vampire_scenario")
    work = sh._normalize_windows_path(os.path.abspath(work))
    if os.sep + "worlds" + os.sep in work + os.sep:
        print(f"REFUSING: the work dir {work} is inside a worlds/ directory")
        sys.exit(2)
    try:
        urllib.request.urlopen("http://127.0.0.1:8000/api/health", timeout=2)
        print("REFUSING: the game answers on :8000 — close it first "
              "(the source world is locked while it runs)")
        sys.exit(2)
    except Exception:
        pass
    if not os.path.exists(os.path.join(src, "world.kuzu")):
        print(f"REFUSING: no world.kuzu under {src}")
        sys.exit(2)

    if os.path.isdir(work):
        shutil.rmtree(work, ignore_errors=True)
    sh.copy_world(src, work)
    for extra in ("params.json",):
        if os.path.exists(os.path.join(src, extra)):
            shutil.copyfile(os.path.join(src, extra),
                            os.path.join(work, extra))
    print(f"[scenario] world copy: {work}", flush=True)

    cast = stage(work, args.fort, args.settled, args.fresh, only=args.only)
    vamps = cast["vampires"]
    vcids = {v["cid"]: label for label, v in vamps.items()}
    pid = cast["player"]["cid"]
    names = cast["names"]
    for label, v in vamps.items():
        print(f"[stage] {label}: {v['name']} ({v['role']}, {v['age']}) "
              f"visible={v['visible']} physical={v['physical']} "
              f"turned_age={v['turned_age']} thirst={v['thirst0']}",
              flush=True)

    tap_dir = os.path.join(work, "vampire_prompts")
    tap_path = os.path.join(work, "_vampire_tap.py")
    with open(tap_path, "w", encoding="utf-8") as fh:
        fh.write(TAP_SOURCE)

    samples: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    entries: List[Dict[str, Any]] = []
    t0 = time.monotonic()
    rooms_seen: Dict[str, List[str]] = defaultdict(list)

    extra_env = {"SOVEREIGN_PROMPT_LOG_DIR": os.path.join(work, "prompt_log")}
    llama = start_llama(main_root, work)
    try:
        try:
            log_text, timeline = _drive(args, work, cast, vamps, vcids,
                                        tap_path, tap_dir, extra_env, samples,
                                        entries, rooms_seen, t0)
        finally:
            stop_llama(llama)
    except ScenarioDead as dead:
        print("\n=== VAMPIRE SCENARIO FAILED — NOTHING WAS OBSERVED ===",
              flush=True)
        print(str(dead), flush=True)
        print(f"idle decisions sampled: {len(entries)}\n"
              f"backend log: {os.path.join(work, 'backend.log')}", flush=True)
        sys.exit(3)
    _report(args, work, cast, vamps, vcids, pid, names, tap_dir, samples,
            entries, rooms_seen, t0, log_text, timeline)


def _drive(args, work, cast, vamps, vcids, tap_path, tap_dir, extra_env,
           samples, entries, rooms_seen, t0):
    last_seq = 0
    wall_deadline = t0 + args.wall_min * 60.0
    phases = list(NIGHT_ONE) + (list(NIGHT_TWO) if args.second_night else [])
    now_abs = cast["start_abs"]
    with TappedServer(_BACKEND, work, port=args.port, probe=True,
                      no_llm=False, extra_env=extra_env,
                      tap_path=tap_path, tap_dir=tap_dir) as server:
        print(f"[scenario] booted on :{server.port}; waiting for llama...",
              flush=True)
        server.wait_llama(timeout_s=900.0)
        print(f"[scenario] llama ready after {time.monotonic() - t0:.0f}s",
              flush=True)
        try:
            server.room()
        except Exception as exc:
            _alive_or_die(server, f"at the first /api/room ({exc})")
            raise

        def poll_log():
            nonlocal last_seq
            try:
                data = server.idle_log(since=last_seq) or {}
                for e in data.get("entries", []):
                    entries.append(e)
                    last_seq = max(last_seq, int(e.get("seq") or 0))
            except Exception as exc:
                print(f"[scenario] idle_log warning: {exc}", flush=True)

        def sample():
            for cid, label in vcids.items():
                s = {"abs": now_abs, "clock": _clock(now_abs)}
                try:
                    d = server.get(f"/api/character/{cid}/debug_dump",
                                   timeout=60.0)
                    s["thirst"] = (d.get("needs") or {}).get("thirst")
                    s["needs_live"] = (d.get("node") or {}).get("needs_live")
                except Exception as exc:
                    s["thirst_err"] = str(exc)[:120]
                try:
                    w = server.get(f"/api/dev/where/{cid}")
                    s["room"] = w.get("room_name")
                    s["room_type"] = w.get("room_type")
                except Exception:
                    pass
                samples[label].append(s)
                if s.get("room") and (not rooms_seen[label]
                                      or rooms_seen[label][-1] != s["room"]):
                    rooms_seen[label].append(s["room"])

        # The timeline: every new tagged log line stamped with the game clock
        # it appeared under (the server's own prints carry no time).
        timeline: List[Dict[str, Any]] = []
        log_off = {"n": 0}

        def stamp():
            try:
                with open(server.log_path, "r", encoding="utf-8",
                          errors="replace") as fh:
                    fh.seek(log_off["n"])
                    chunk = fh.read()
                    log_off["n"] = fh.tell()
            except Exception:
                return
            for l in chunk.splitlines():
                if l.startswith(LOG_TAGS) or l.startswith("[vtap]") or (
                        (l.startswith("[needs]") or l.startswith("[actor]"))
                        and (any(v["name"] in l for v in vamps.values()))):
                    timeline.append({"clock": _clock(now_abs),
                                     "dark": _hour_dark(now_abs),
                                     "line": l})

        _alive_or_die(server, "before the first sample")
        sample()
        next_sample = now_abs + 60
        stop = False
        ticks_ok = 0
        tick_fail_streak = 0
        for span, step in phases:
            if stop:
                break
            end = now_abs + span
            while now_abs < end:
                if time.monotonic() > wall_deadline:
                    print("[scenario] wall budget spent — stopping the drive",
                          flush=True)
                    stop = True
                    break
                # A dead backend is the end of the run, not a warning.
                _alive_or_die(server, f"at game clock {_clock(now_abs)}")
                try:
                    res = server.tick(step)
                    got = _abs_from_tick(res)
                    now_abs = got if got is not None else now_abs + step
                    ticks_ok += 1
                    tick_fail_streak = 0
                    if res.get("game_over"):
                        print("[scenario] GAME OVER returned by tick",
                              flush=True)
                        stop = True
                        break
                except Exception as exc:
                    print(f"[scenario] tick warning: {exc}", flush=True)
                    _alive_or_die(server, f"during a tick (last error: {exc})")
                    tick_fail_streak += 1
                    if tick_fail_streak >= MAX_TICK_FAILS:
                        raise ScenarioDead(
                            f"{tick_fail_streak} ticks in a row failed with "
                            f"the backend process still up (last error: "
                            f"{exc}).\n--- backend log tail ---\n"
                            f"{server._log_tail(40)}\n--- end of log tail ---")
                    now_abs += step
                try:
                    server.pulse(1, gap_s=0)
                    time.sleep(5.3)
                    server.pulse(1, gap_s=0)
                except Exception as exc:
                    print(f"[scenario] pulse warning: {exc}", flush=True)
                    _alive_or_die(server, f"during a pulse (last error: {exc})")
                poll_log()
                stamp()
                if now_abs >= next_sample:
                    sample()
                    next_sample = now_abs + 60
                    th = ", ".join(
                        f"{samples[l][-1].get('thirst')}@"
                        f"{samples[l][-1].get('room')}" for l in vamps)
                    print(f"[scenario] {_clock(now_abs)} thirst/room: {th} "
                          f"(decisions so far {len(entries)}, "
                          f"{time.monotonic() - t0:.0f}s)", flush=True)
                time.sleep(0.2)
        # let an in-flight decision land
        for _ in range(3):
            try:
                time.sleep(5.3)
                server.pulse(1, gap_s=0)
            except Exception:
                pass
        poll_log()
        stamp()
        sample()
        # NOT a regression gate for what the vampires do — but a run in which
        # the backend died, never answered a tick, or whose idle engine decided
        # nothing for ANYONE observed nothing, and says so loudly.
        _alive_or_die(server, "by the end of the drive")
        if ticks_ok == 0:
            raise ScenarioDead(
                "not one /api/tick was answered, so no game time was ever "
                f"spent.\n--- backend log tail ---\n{server._log_tail(40)}\n"
                "--- end of log tail ---")
        if not entries:
            raise ScenarioDead(
                f"zero idle decisions were sampled over {ticks_ok} answered "
                "ticks: /api/idle/log never held an entry for anyone, so the "
                "idle engine did not run (or the log could not be read — see "
                "the idle_log warnings above).\n--- backend log tail ---\n"
                f"{server._log_tail(40)}\n--- end of log tail ---")
        log_text = server.log_text()
    return log_text, timeline


def _report(args, work, cast, vamps, vcids, pid, names, tap_dir, samples,
            entries, rooms_seen, t0, log_text, timeline):
    # ------------------------------------------------------------------ parse
    lines = log_text.splitlines()
    vnames = {v["name"]: label for label, v in vamps.items()}

    def _is_vamp_line(l):
        return any(n in l for n in vnames) or any(c in l for c in vcids)

    tagged = [l for l in lines if l.startswith(LOG_TAGS) or (
        l.startswith("[needs]") and _is_vamp_line(l)
        and ("forced" in l or "thirst" in l))]
    actor_lines = [l for l in lines if l.startswith("[actor]")
                   and _is_vamp_line(l)]
    mortal_feed = [l for l in lines if "feed chosen by a mortal" in l
                   or "feed by a mortal" in l]
    bite_re = re.compile(r"^\[bite\] (\S+) -> (\S+): (\w+) \(asked (\w+|None), "
                         r"willing=(\w+), asleep=(\w+), witnesses=(\d+), "
                         r"knew=(\d+), case=([^)]*)\)")
    kill_re = re.compile(r"^\[bite\] (\S+) KILLED (\S+) \(seen=(\w+), "
                         r"seers=(\d+), knew=(\d+)\)")
    bites = []
    for l in lines:
        m = bite_re.match(l)
        if m:
            bites.append({"biter": m.group(1), "target": m.group(2),
                          "kind": m.group(3), "asked": m.group(4),
                          "asleep": m.group(6) == "True",
                          "witnesses": int(m.group(7)),
                          "knew": int(m.group(8)),
                          "case": m.group(9)})
            continue
        m = kill_re.match(l)
        if m:
            bites.append({"biter": m.group(1), "target": m.group(2),
                          "kind": "kill", "asked": None, "asleep": None,
                          "witnesses": int(m.group(4)),
                          "knew": int(m.group(5)),
                          "seen": m.group(3) == "True"})
    player_bitten = [b for b in bites if b["target"] == pid]
    guard_lines = [l for l in lines if l.startswith("[vampire-balance]")]
    sun_lines = [l for l in lines if l.startswith("[sun]")]
    tracebacks = log_text.count("Traceback (most recent call last)")
    vamp_entries = [e for e in entries if e.get("cid") in vcids]
    victims = sorted({b["target"] for b in bites})

    after = aftermath(work, cast, victims)

    # per-vampire table
    table = {}
    for label, v in vamps.items():
        mine = [e for e in vamp_entries if e.get("cid") == v["cid"]]
        decisions = [e for e in mine if e.get("reasoning")]
        feeds = [e for e in mine if (e.get("intent") == "feed")]
        vb = [b for b in bites if b["biter"] == v["cid"]]
        kinds = defaultdict(int)
        for b in vb:
            kinds[b["kind"]] += 1
        table[label] = {
            "name": v["name"], "model_decisions": len(decisions),
            "all_log_entries": len(mine),
            "intents": dict(Counter(str(e.get("intent")) for e in mine)),
            "applied": dict(Counter(str(e.get("applied")) for e in mine)),
            "feed_attempts": len(feeds),
            "feed_applied": [e.get("applied") for e in feeds],
            "bites_by_kind": dict(kinds),
            "kills": kinds.get("kill", 0), "turns": kinds.get("turn", 0),
            "guards": [l for l in guard_lines if v["cid"] in l],
            "witnesses": sum(b.get("witnesses") or 0 for b in vb),
            "witnesses_who_knew_the_face": sum(b.get("knew") or 0
                                               for b in vb),
            "cases": [b.get("case") for b in vb
                      if b.get("case") not in (None, "None", "")],
            "rooms": rooms_seen[label],
            "thirst_series": [(s["clock"][11:], s.get("thirst"))
                              for s in samples[label]],
        }

    # sun-sick in the dark? (stamped to the tick it appeared after; a line
    # at the dawn/dusk edge can straddle, so it is reported, not failed)
    sun_dark = [t for t in timeline
                if t["line"].startswith("[sun]") and "sun-sick" in t["line"]
                and t["dark"] is True]

    report = {"cast": cast, "table": table, "bites": [
        dict(b, biter_name=names.get(b["biter"], b["biter"]),
             target_name=names.get(b["target"], b["target"]))
        for b in bites],
        "aftermath": after, "mortal_feed_lines": mortal_feed,
        "player_bitten_headless": player_bitten,
        "tracebacks": tracebacks, "tagged_lines": tagged,
        "actor_lines": actor_lines, "sun_lines": sun_lines,
        "sun_sick_in_dark": sun_dark, "timeline": timeline,
        "vampire_decisions": vamp_entries,
        "prompt_files": sorted(os.listdir(tap_dir))
        if os.path.isdir(tap_dir) else [],
        "wall_s": round(time.monotonic() - t0)}
    rpath = os.path.join(work, "vampire_report.json")
    with open(rpath, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1, default=str)

    # a readable prompt sample: the first vampire prompt the tap saved
    sample_path = None
    for fn in report["prompt_files"]:
        try:
            with open(os.path.join(tap_dir, fn), encoding="utf-8") as fh:
                rec = json.load(fh)
            msgs = rec.get("messages") or []
            user = next((m.get("content") for m in msgs
                         if m.get("role") == "user"), None)
            if not user:
                continue
            sample_path = os.path.join(work, "vampire_prompt_sample.txt")
            with open(sample_path, "w", encoding="utf-8") as fh:
                fh.write(f"# {rec.get('name')} ({fn})\n\n"
                         f"========== SYSTEM ==========\n"
                         f"{next((m.get('content') for m in msgs if m.get('role') == 'system'), '')}"
                         f"\n\n========== USER MESSAGE ==========\n{user}"
                         f"\n\n========== RAW REPLY ==========\n"
                         f"{rec.get('content')}\n")
            break
        except Exception:
            continue

    # ----------------------------------------------------------------- print
    print("\n=== VAMPIRE SCENARIO REPORT ===", flush=True)
    for label, row in table.items():
        print(f"\n[{label}] {row['name']}", flush=True)
        for k, val in row.items():
            if k in ("name",):
                continue
            print(f"  {k}: {val}", flush=True)
    print("\n[bites]", flush=True)
    for b in report["bites"]:
        print(f"  {b['biter_name']} -> {b['target_name']}: {b['kind']} "
              f"asleep={b.get('asleep')} witnesses={b.get('witnesses')} "
              f"knew={b.get('knew')} case={b.get('case')}", flush=True)
    if not bites:
        print("  <none>", flush=True)
    print("\n[aftermath]", json.dumps(after, ensure_ascii=False, indent=1,
                                      default=str), flush=True)
    print("\n[vampire decisions, verbatim reasoning]", flush=True)
    for e in vamp_entries:
        if e.get("reasoning") or e.get("intent") == "feed":
            print(f"  {e.get('clock')} {e.get('name')}: {e.get('intent')} "
                  f"-> {e.get('applied')} on {e.get('target')} | "
                  f"{e.get('reasoning')}", flush=True)
    print("\n[timeline: tagged lines by game clock]", flush=True)
    for t in timeline[:300]:
        if t["line"].startswith("[vtap]"):
            continue
        print(f"  {t['clock'][11:]}{' (dark)' if t['dark'] else ''} "
              f"{t['line'][:220]}", flush=True)
    print(f"\nsun-sick lines stamped in the dark: {len(sun_dark)}",
          flush=True)
    print(f"\nmortal feed lines: {len(mortal_feed)}; lord bitten headless: "
          f"{len(player_bitten)}; tracebacks: {tracebacks}", flush=True)
    print(f"prompt sample: {sample_path}\nreport: {rpath}\n"
          f"backend log: {os.path.join(work, 'backend.log')}", flush=True)

    broke = []
    if mortal_feed:
        broke.append("a mortal chose feed")
    if player_bitten:
        broke.append("the lord was bitten headless")
    kills = [b for b in bites if b["kind"] == "kill"]
    if len(kills) > 1:
        broke.append("more than one NPC-bite death in the keep (G2)")
    if broke:
        print("INVARIANT BROKEN: " + "; ".join(broke), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
