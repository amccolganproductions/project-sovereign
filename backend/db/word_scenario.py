"""Headless HTTP word-of-mouth scenario — news reaches the lord by mouth or by
post, never as a toast (the user's rule, 2026-09-03 and 2026-09-23).

WHAT THIS DRIVES: a real uvicorn on a copy of the probe testbed, the lord
standing in a room of his own keep.

  HOUSEHOLD  A named servant of his house falls ill (GET /api/dev/take_ill —
             the real lifecycle take_ill). Then ONLY POST /api/idle/pulse,
             never /api/tick. It asserts:
               * no line about the illness rides the take_ill response or any
                 pulse's events (no toast);
               * the game clock never moves on a pulse;
               * a servant of the house sets out with the word on pulses
                 alone, and the walk-up is STAGED with why = the facts:
                 /api/room delivers her approach with `opener` and no
                 written line, and her first turn's prompt carries the why
                 (DYN_ENTRY_REASON: the sick soul's name and the fact);
               * the walk-up alone tells nothing; the word is told on her
                 first spoken line (POST /api/parley/interject {opener},
                 what the client's openerInActiveParley does): the lord
                 has seen the event and his journal holds the fact.
  FAR, TIE   A far noble who has met the lord and likes him falls ill. The
             word waits for a letter from that house. The clock moves (POST
             /api/tick) and, under SOVEREIGN_NO_LLM, NO letter is written —
             never a canned body. Then a stub drafter is switched on (a flag
             file) and the clock moves again: ONE news letter is minted at
             the sender's hall, addressed to the lord, carrying the event.
  FAR, NONE  A far noble with no tie falls ill: no word, no letter.

THE MODEL IS STUBBED, ON PURPOSE, AND ONLY HERE. main.py builds its client
against 127.0.0.1:8080, where the user's llama-server may well be up; the
server runs with SOVEREIGN_NO_LLM=1 and a dead HTTP proxy. A sitecustomize.py
written into this scenario's scratch dir (PYTHONPATH) patches the SERVER
process after import: main.ai_client becomes a stub that answers a parley
turn (max_tokens 900, the opener lane's dialogue call) with a fixed line and
logs the prompt it was handed, refusing every other call; and word._voice /
word._draft_letter (the letter drafter, live only while the flag file
exists). No production code knows this seam exists.
States are asserted, never words.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\word_scenario.py [--keep]

The source world is SOVEREIGN_PROBE_SRC_DB if set, else the main checkout's
probe testbed (backend/db/probe_testbed.json). Scratch goes under
SOVEREIGN_PROBE_WORK_DIR when set, else a temp dir (removed unless --keep).
"""
import json
import os
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

PASSED: List[str] = []
FAILED: List[str] = []

MAX_PULSES = 70   # a walk-up waits its turn behind any other petitioner
# --o5=shown / --o5=left: the household walk-up is asked HELD (defer_word, as
# the client asks a walk-up) and O5 is checked in place of the plain line.
O5_MODE = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--o5=")),
               "")
ILLNESS_MARKERS = ("gravely ill", "taken ill", "sickbed", "fever")


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS: " if cond else "FAIL: ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def _source_db() -> str:
    env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env:
        return sh._normalize_windows_path(env)
    main_root = sh.find_main_checkout()
    tb = os.path.join(main_root, "backend", "db", "probe_testbed.json")
    with open(tb, "r", encoding="utf-8") as f:
        wid = json.load(f)["world_id"]
    return sh._normalize_windows_path(
        os.path.join(main_root, "backend", "worlds", wid, "world.kuzu"))


_STUB = r'''
# SCENARIO-ONLY SEAM (backend/db/word_scenario.py). Loaded through PYTHONPATH
# into the scenario's own uvicorn; nothing in the game imports it.
import importlib.abc
import json
import os
import sys
import time

_FLAG = os.environ.get("WORD_STUB_FLAG")
_LOG = os.environ.get("WORD_STUB_LOG")


def _log(rec):
    try:
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _FakeAI:
    """A parley turn (max_tokens 900) answers in shape with a stub line and
    its prompt is logged; nothing else may reach a model here."""

    def __init__(self):
        from types import SimpleNamespace as _NS
        self._ns = _NS
        self.chat = _NS(completions=_NS(create=self._create))

    def _create(self, **kw):
        if kw.get("max_tokens") != 900:
            raise RuntimeError("no model in this scenario")
        prompt = "\n".join(str(m.get("content") or "")
                           for m in (kw.get("messages") or []))
        _log({"kind": "turn", "prompt": prompt})
        content = json.dumps({"thought": "stub", "action": "",
                              "speech": "Stub first line, my lord.",
                              "stated_facts": {}, "leave_room": False,
                              "whisper": False})
        return self._ns(choices=[self._ns(message=_Msg(content))], usage=None)


def _patch(name, mod):
    if name == "main":
        mod.ai_client = _FakeAI()
    elif name == "db.word":
        _orig_voice = mod._voice

        def _voice():
            if _FLAG and os.path.exists(_FLAG):
                return object()
            return _orig_voice()

        def _draft_letter(client, payload):
            _log({"kind": "letter", "payload": payload})
            return "[stub letter] " + " ".join(payload.get("facts") or [])
        mod._voice = _voice
        mod._draft_letter = _draft_letter


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname not in ("main", "db.word"):
            return None
        spec = None
        for f in sys.meta_path:
            if f is self or not hasattr(f, "find_spec"):
                continue
            spec = f.find_spec(fullname, path, target)
            if spec is not None:
                break
        if spec is None or spec.loader is None:
            return None
        orig = spec.loader.exec_module

        def exec_module(module, _o=orig, _n=fullname):
            _o(module)
            _patch(_n, module)
        spec.loader.exec_module = exec_module
        return spec


sys.meta_path.insert(0, _Finder())
'''


def _stub_log(path: str) -> List[Dict[str, Any]]:
    out = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def _pick_cast(conn, pid, seat):
    """(servant, keep_room, tied_far, untied_far) off the world copy."""
    from db import drama_engine as de
    from db import post_engine as pe
    from db import word
    today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
    roster = de._load_roster(conn, seat)
    from db.household_generator import page_of
    pg = page_of(conn, pid)
    servants = [m["cid"] for m in sorted(roster, key=lambda m: m["cid"])
                if m["cid"] not in (pid, pg) and m.get("role_key")
                and not m.get("is_placeholder")
                and (m.get("age") or 0) >= 16]
    servant = servants[0] if servants else None
    rooms = ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                          "(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                          "WHERE b.type = 'Structure' AND r.type = 'Room' "
                          "RETURN r.id, r.blob ORDER BY r.id", {"f": seat})
    keep_room = None
    for rid, blob in rooms:
        try:
            role = (json.loads(blob or "{}") or {}).get("room_role")
        except (TypeError, ValueError):
            role = None
        if role == "great_hall":
            keep_room = rid
            break
    keep_room = keep_room or (rooms[0][0] if rooms else None)
    far = []
    for cid, dob in ph.rows(conn, "MATCH (c:Character) WHERE coalesce("
                                  "c.is_noble, false) AND coalesce(c.is_dead, "
                                  "false) = false AND c.dob IS NOT NULL AND NOT "
                                  "'Player' IN c.roles RETURN c.id, c.dob "
                                  "ORDER BY c.id"):
        age = today.year - dob.year - ((today.month, today.day)
                                       < (dob.month, dob.day))
        if age < 18:
            continue
        place = pe.place_of_char(conn, cid)
        if place and place != seat:
            far.append((cid, place))
    untied = next((c for c, p in far
                   if word.far_sender(conn, pid, [c], p) is None), None)
    # A tied noble whose own house holds no closer tie: the sender is then
    # the noble herself, and the letter's origin is known before boot.
    tied = None
    lord_kin = word._kin(conn, pid)
    for c, p in far:
        if c == untied:
            continue
        house = {c} | word._kin(conn, c)
        if any(word._tie(conn, pid, h, lord_kin) for h in house):
            continue
        tied = (c, p)
        break
    return servant, keep_room, tied, untied, servants[1:3]


def main() -> None:
    keep = "--keep" in sys.argv
    src = _source_db()
    print(f"[scenario] source world: {src}", flush=True)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    work = (os.path.join(base, "word_scenario") if base
            else tempfile.mkdtemp(prefix="word_scenario_"))
    if os.path.isdir(work) and base:
        shutil.rmtree(work, ignore_errors=True)
    sh.copy_world(src, work)

    # --- phase 0: read the copy, pick the cast, stage the tie ----------------
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    try:
        ph.wire(conn)
        pid, seat = ph.world_ids(conn)
        servant, keep_room, tied, untied, o5_sick = _pick_cast(conn, pid, seat)
    finally:
        ph.close_world(db, conn)
    print(f"[scenario] lord {pid[:10]} seat {seat} room {keep_room}; servant "
          f"{servant}; tied {tied}; untied {untied}", flush=True)
    check("substrate: a named servant of the house", bool(servant))
    check("substrate: a room of the lord's keep", bool(keep_room))
    check("substrate: a far noble to tie", bool(tied))
    check("substrate: a far noble with no tie", bool(untied))
    check("substrate: two more servants for O5", len(o5_sick) == 2)
    if FAILED:
        return _finish(work, keep)
    t_cid, t_place = tied
    stmts = [
        ("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) "
         "DELETE r", {"a": t_cid, "b": pid}),
        ("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
         "CREATE (a)-[:OPINION_OF {score: 60}]->(b)", {"a": t_cid, "b": pid}),
        ("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
         "CREATE (a)-[:HAS_MET]->(b)", {"a": t_cid, "b": pid}),
        ("MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
         {"c": servant}),
        ("MATCH (g:GameState) SET g.current_time = 600", {}),
    ]
    sh.stage_cypher(work, stmts)

    hooks = os.path.join(work, "_word_hooks")
    os.makedirs(hooks, exist_ok=True)
    with open(os.path.join(hooks, "sitecustomize.py"), "w",
              encoding="utf-8") as f:
        f.write(_STUB)
    flag = os.path.join(work, "_word_voice_on")
    stub_log = os.path.join(work, "_word_stub.jsonl")
    for p in (flag, stub_log):
        if os.path.exists(p):
            os.remove(p)
    env = {"HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
           "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9",
           "NO_PROXY": "", "no_proxy": "",
           "PYTHONPATH": hooks + os.pathsep + os.environ.get("PYTHONPATH", ""),
           "WORD_STUB_FLAG": flag, "WORD_STUB_LOG": stub_log}

    with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=True,
                           extra_env=env) as server:
        check("the realm answers on a world copy", True)
        # The page's once-ever hello out of the way (it would hold the one-
        # at-a-time audience queue for its whole TTL), the lord in his hall.
        server.post("/api/dev/valet/intro", {"done": True, "sweep": True})
        server.get(f"/api/dev/teleport/{keep_room}")
        server.get("/api/room")

        # ============ HOUSEHOLD: by mouth, on pulses alone ==================
        ill = server.get(f"/api/dev/take_ill/{servant}")
        check("household: take_ill answers", bool(ill.get("ok")), str(ill))
        check("household: no toast in the take_ill response",
              not any(m in str(e).lower() for e in ill.get("events") or []
                      for m in ILLNESS_MARKERS), str(ill.get("events")))
        wd = server.get("/api/dev/word")
        mine = [i for i in wd.get("items") or []
                if servant in (i.get("subjects") or [])
                and i.get("kind") == "illness"]
        item = mine[0] if mine else {}
        ev_id = item.get("ev_id")
        check("household: the word is recorded, household, pending",
              item.get("scope") == "household" and item.get("state") == "pending",
              str(item))
        hud0 = server.get("/api/player/hud")
        clock0 = (hud0.get("date"), hud0.get("time"))

        leaks: List[str] = []
        clock_moves: List[Any] = []
        bearer: Optional[str] = None
        entry: Dict[str, Any] = {}
        told_early = False
        for k in range(1, MAX_PULSES + 1):
            if k > 1:
                time.sleep(5.2)
            res = server.post("/api/idle/pulse", {}, timeout=60.0)
            for e in res.get("events") or []:
                if any(m in str(e).lower() for m in ILLNESS_MARKERS):
                    leaks.append(str(e))
            h = server.get("/api/player/hud")
            if (h.get("date"), h.get("time")) != clock0:
                clock_moves.append((k, h.get("date"), h.get("time")))
            wd = server.get("/api/dev/word")
            cur = next((i for i in wd.get("items") or []
                        if i.get("ev_id") == ev_id), {})
            if cur.get("carrier") and not bearer:
                bearer = cur["carrier"]
                print(f"[pulse {k:2d}] {bearer} carries the word", flush=True)
            if bearer:
                # What the client does after each pulse: read the room. Her
                # approach arrives as an entry event and opens the talk on
                # her, MUTE (PLAN_opener): no written line rides it.
                ev = server.get("/api/room").get("entry_event") or {}
                if ev.get("npc_id") == bearer and ev.get("kind") == "approach":
                    entry = ev
                    print(f"[pulse {k:2d}] the walk-up arrives: "
                          f"{json.dumps(ev)[:300]}", flush=True)
                    cur = next((i for i in server.get("/api/dev/word").get(
                        "items") or [] if i.get("ev_id") == ev_id), {})
                    told_early = (cur.get("state") == "delivered"
                                  or bool(cur.get("known")))
                    break
            print(f"[pulse {k:2d}] state={cur.get('state')} "
                  f"carrier={cur.get('carrier')}", flush=True)

        check("household: no illness line in any pulse's events", not leaks,
              f"leaks={leaks}")
        check("household: the game clock never moved on a pulse",
              not clock_moves, f"moves={clock_moves}")
        check("household: a servant of the house set out with the word",
              bool(bearer))
        check("household: /api/room delivers her walk-up with `opener` and "
              "no written line", bool(entry) and entry.get("opener") is True
              and not entry.get("speech"), json.dumps(entry)[:300])
        check("household: the walk-up alone tells nothing (not before her "
              "first line)", bool(entry) and not told_early)
        if O5_MODE and entry:
            # O5 on the day's FIRST household word: a second word the same
            # morning found no bearer in 70 pulses (run 1, see the results),
            # so each O5 way gets its own boot.
            _o5_check(server, f"O5/{O5_MODE}", O5_MODE, bearer, ev_id)
            return _finish(work, keep)
        turn: Dict[str, Any] = {}
        if entry:
            # Her first word, as the client's openerInActiveParley asks it
            # (it retries a {spoke: false, retryable} answer; so do we).
            for _try in range(3):
                r = server.post("/api/parley/interject", {"opener": bearer},
                                timeout=120.0)
                if r.get("spoke"):
                    turn = r.get("turn") or {}
                    break
                print(f"[opener] not spoken: {r}", flush=True)
                if not r.get("retryable"):
                    break
                time.sleep(2.0)
        check("household: her first word is a real turn of the talk",
              turn.get("winner_id") == bearer
              and turn.get("speech") == "Stub first line, my lord.", str(turn)[:300])
        prompts = [r.get("prompt") or "" for r in _stub_log(stub_log)
                   if r.get("kind") == "turn"]
        p1 = prompts[0] if prompts else ""
        why_line = next((ln for ln in p1.splitlines()
                         if "HOW YOU CAME INTO THIS TALK" in ln), "")
        s_name = ""
        try:
            s_name = server.get(f"/api/dev/memories/{servant}").get("name") or ""
        except Exception:
            pass
        check("household: the walk-up was staged with why = the facts (her "
              "first turn's prompt carries it)",
              "gravely ill" in why_line and (not s_name or s_name in why_line),
              f"why_line={why_line!r} prompts={len(prompts)}")
        cur = next((i for i in server.get("/api/dev/word").get("items")
                    or [] if i.get("ev_id") == ev_id), {})
        delivered = cur.get("state") == "delivered" and cur.get("known")
        check("household: on her first line the lord has seen it",
              bool(delivered), str(cur))
        mems = server.get(f"/api/dev/memories/{pid}").get("memories") or []
        jl = [m.get("text") or "" for m in mems
              if m.get("memory_type") == "journal"
              and "brought me word" in (m.get("text") or "")]
        check("household: his journal holds the fact",
              any("gravely ill" in t for t in jl), f"journal={jl[:3]}")
        # The lord closes the talk, as the client would, before the far half.
        server.post("/api/parley/leave", {})

        # O5 (word told when SHOWN, review N10) runs on its own boot with
        # --o5=shown | --o5=left (the household walk-up above, held). With
        # --o5-same-day it is also tried on two more words this morning: in
        # run 1 neither found a bearer in 70 pulses (opener_live_results2).
        if "--o5-same-day" in sys.argv:
            for o5_way, o5_cid in zip(("shown", "left"), o5_sick):
                _o5_trial(server, o5_way, o5_cid, ev_id_seen=ev_id)

        # ============ FAR: by post along ties, never canned ==================
        t_ill = server.get(f"/api/dev/take_ill/{t_cid}")
        u_ill = server.get(f"/api/dev/take_ill/{untied}")
        check("far: no toast for either far illness",
              not any(m in str(e).lower()
                      for e in (t_ill.get("events") or [])
                      + (u_ill.get("events") or [])
                      for m in ILLNESS_MARKERS))
        wd = server.get("/api/dev/word")
        t_item = next((i for i in wd.get("items") or []
                       if t_cid in (i.get("subjects") or [])
                       and i.get("kind") == "illness"), {})
        u_open = [i for i in wd.get("items") or []
                  if untied in (i.get("subjects") or [])
                  and i.get("state") in ("pending", "carrying", "lettered")]
        check("far/tie: the word waits for a letter from the tied house",
              t_item.get("scope") == "far" and t_item.get("state") == "pending"
              and t_item.get("sender") == t_cid, str(t_item))
        check("far/no tie: no word travels", not u_open, str(u_open))
        t_ev = t_item.get("ev_id")

        def _news_letters():
            st = server.get("/api/dev/post_state")
            return [l for l in st.get("letters") or []
                    if l.get("intent") == "news"
                    and set(l.get("word_events") or []) & {t_ev}]

        # A day on the clock: the sender sits down to write — and has no
        # voice (SOVEREIGN_NO_LLM, no stub): no letter at all.
        server.tick(minutes=1440)
        server.tick(minutes=61)
        check("far/tie: with no voice, NO letter is sent (never canned)",
              not _news_letters(), str(_news_letters()))
        # The stub drafter speaks: the next passes draft and seal the letter.
        with open(flag, "w", encoding="utf-8") as f:
            f.write("on")
        # The clock's scan finds the word due; the draft rides the one
        # background slot when it is free (the pulse offers it too), and the
        # letter is sealed on the pass after the drafter answers.
        server.tick(minutes=61)
        letters = _news_letters()
        for _k in range(10):
            if letters:
                break
            time.sleep(5.2)
            server.post("/api/idle/pulse", {}, timeout=60.0)
            letters = _news_letters()
        lt = letters[0] if letters else {}
        check("far/tie: one news letter is minted", len(letters) == 1,
              str(letters))
        check("far/tie: from the tied soul, to the lord",
              lt.get("sender_cid") == t_cid and lt.get("recipient_cid") == pid,
              str(lt))
        check("far/tie: minted at the sender's hall — the post carries it",
              lt.get("from_place") == t_place and lt.get("to_place") == seat,
              f"from={lt.get('from_place')} to={lt.get('to_place')} "
              f"want {t_place} -> {seat}")
        check("far/tie: the body is the drafter's, not a canned one",
              str(lt.get("body") or "").startswith("[stub letter]"),
              str(lt.get("body")))
        drafts = [r for r in _stub_log(stub_log) if r.get("kind") == "letter"]
        check("far/tie: the drafter was handed the fact",
              any("gravely ill" in " ".join(r["payload"].get("facts") or [])
                  for r in drafts), str(drafts[-1:]))
        st = server.get("/api/dev/post_state")
        u_letters = [l for l in st.get("letters") or []
                     if l.get("intent") == "news"
                     and l.get("sender_cid") == untied]
        check("far/no tie: no letter from the untied house", not u_letters,
              str(u_letters))
        if FAILED:
            print(f"[DIAGNOSIS] log tail:\n{server._log_tail(80)}", flush=True)
    return _finish(work, keep)


def _word_item(server, ev_id):
    return next((i for i in server.get("/api/dev/word").get("items") or []
                 if i.get("ev_id") == ev_id), {})


def _o5_trial(server, way: str, sick: str, ev_id_seen=None) -> None:
    """O5 (word told when shown): `sick` falls ill; a household bearer walks
    up; her first line is asked HELD (defer_word true, as the client asks a
    walk-up's). way "shown": nothing told after the line is written; told on
    POST /api/parley/opener_shown. way "left": the lord leaves the talk before
    it is shown - nothing is told, and a late opener_shown tells nothing."""
    tag = f"O5/{way}"
    ill = server.get(f"/api/dev/take_ill/{sick}")
    item = next((i for i in server.get("/api/dev/word").get("items") or []
                 if sick in (i.get("subjects") or [])
                 and i.get("kind") == "illness"), {})
    ev = item.get("ev_id")
    check(f"{tag}: the word is recorded, pending", bool(ill.get("ok"))
          and item.get("state") == "pending" and ev != ev_id_seen, str(item))
    if not ev:
        return
    bearer, entry = None, {}
    log0 = len(server.log_text())
    for k in range(1, MAX_PULSES + 1):
        time.sleep(5.2)
        server.post("/api/idle/pulse", {}, timeout=60.0)
        cur = _word_item(server, ev)
        if cur.get("carrier") and not bearer:
            bearer = cur["carrier"]
            print(f"[{tag} pulse {k:2d}] {bearer} carries the word", flush=True)
        if bearer:
            e = server.get("/api/room").get("entry_event") or {}
            if e.get("npc_id") == bearer and e.get("kind") == "approach":
                entry = e
                print(f"[{tag} pulse {k:2d}] the walk-up arrives", flush=True)
                break
    check(f"{tag}: the bearer walks up with `opener`",
          bool(entry) and entry.get("opener") is True, json.dumps(entry)[:300])
    if not entry:
        cur = _word_item(server, ev)
        print(f"[{tag}] DIAGNOSIS: item {cur}; carrying "
              f"{server.get('/api/dev/word').get('carrying')}", flush=True)
        for ln in server.log_text()[log0:].splitlines():
            if any(k in ln for k in ("[word]", "[approach]", "[opening_pace]",
                                     "sets out", "Traceback", "Error")):
                print(f"[{tag}]   log: {ln[:260]}", flush=True)
        return
    _o5_check(server, tag, way, bearer, ev)


def _o5_check(server, tag: str, way: str, bearer: str, ev: str) -> None:
    """The held line and what it tells (see _o5_trial), from the moment her
    walk-up has arrived."""
    turn: Dict[str, Any] = {}
    for _try in range(3):
        r = server.post("/api/parley/interject",
                        {"deliberate": False, "auto": False,
                         "opener": bearer, "defer_word": True}, timeout=120.0)
        if r.get("spoke"):
            turn = r.get("turn") or {}
            break
        if not r.get("retryable"):
            break
        time.sleep(2.0)
    check(f"{tag}: her held first line is a real turn",
          turn.get("winner_id") == bearer, str(turn)[:300])
    cur = _word_item(server, ev)
    print(f"[{tag}] after the line is WRITTEN (held): state={cur.get('state')} "
          f"known={cur.get('known')}", flush=True)
    check(f"{tag}: NOT told once her line is written (held)",
          cur.get("state") != "delivered" and not cur.get("known"), str(cur))
    if way == "shown":
        sh_r = server.post("/api/parley/opener_shown", {"cid": bearer})
        cur = _word_item(server, ev)
        print(f"[{tag}] after opener_shown: {sh_r} state={cur.get('state')} "
              f"known={cur.get('known')}", flush=True)
        check(f"{tag}: opener_shown answers told=true", sh_r.get("told") is True,
              str(sh_r))
        check(f"{tag}: told once SHOWN (delivered, known)",
              cur.get("state") == "delivered" and bool(cur.get("known")),
              str(cur))
        again = server.post("/api/parley/opener_shown", {"cid": bearer})
        check(f"{tag}: a second opener_shown is a no-op (idempotent)",
              again.get("told") is False, str(again))
        server.post("/api/parley/leave", {})
    else:
        server.post("/api/parley/leave", {})
        cur = _word_item(server, ev)
        print(f"[{tag}] after the lord LEFT unshown: state={cur.get('state')} "
              f"known={cur.get('known')} carrier={cur.get('carrier')}",
              flush=True)
        check(f"{tag}: a talk left before it was shown tells nothing",
              cur.get("state") != "delivered" and not cur.get("known"),
              str(cur))
        late = server.post("/api/parley/opener_shown", {"cid": bearer})
        cur = _word_item(server, ev)
        check(f"{tag}: a late opener_shown (talk gone) tells nothing",
              late.get("told") is False and cur.get("state") != "delivered"
              and not cur.get("known"), f"{late} {cur}")


def _finish(work: str, keep: bool) -> None:
    if not keep and not os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
