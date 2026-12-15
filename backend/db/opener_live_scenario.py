"""THE SEEKER'S FIRST WORD, LIVE - the opener lane over HTTP with the real model.

The player, 2026-11-30 (PLAN_opener): "if they want to speak something private,
they just blurt it out in front of everyone because they didn't know who was
present before they got to me ... Maybe, if on their first turn, they have the
full parley prompt, it would make them weigh up whether they want to blurt
something out or not." The walk-up's written line is retired; a seeker speaks
her first words IN the talk (POST /api/parley/interject {opener}), with her why
(DYN_ENTRY_REASON, first line) and her own reckoning (DYN_SEEK_MIND, first three
lines). This drives that lane as the client does, on world copies, with the
REAL local model:

  O1 a plain errand, the lord alone: her first line comes, in her voice, with
     her errand; seconds from the entry event to her line.
  O2 a PRIVATE reason (one of her own secrets, its other party standing in the
     lord's room with one or two more souls): her first line verbatim, whether
     she whispered or asked for a word alone. Prose is reported, not judged.
  O3 her lines 2-4 (the lord answers neutrally): DYN_SEEK_MIND is in the
     prompts of her lines 1-3 and not in her 4th (the prompt ring).
  O4 two seekers at once (the second must not steal the talk); a knock at his
     shut door answered while he is already in a talk (`opener_turn`).

THE SEEK IS THE IDLE ENGINE'S OWN. The probe lever (/api/idle/pulse with
nudge_cid, SOVEREIGN_PROBE=1) runs _snapshot_context -> _decide_understudy ->
_execute(seek_person at the lord) -> _begin_search -> the walk -> _finish_found
-> _stage_arrival. The ONE seam: a sitecustomize.py (PYTHONPATH, this scenario's
scratch only) wraps idle_engine._decide_understudy so the decision for a staged
cid carries the `why` and `reasoning` a model decision would have written
(read from a JSON file the scenario writes before each nudge). Request shapes
are the client's own (bug inbox 2026113*/client.json: /api/parley/interject
{deliberate, auto, opener}, /api/chat/stream, /api/parley/leave {}).

A seeker who never speaks, or a canned line, is a BUG and is reported with the
log lines around it.

Usage (main checkout venv; NEVER port 8000):
    backend\\.venv\\Scripts\\python.exe backend\\db\\opener_live_scenario.py
        [--ways O1,O2,O3,O4] [--trials 3] [--src <world.kuzu>] [--out <md>]
"""
import argparse
import glob
import json
import os
import re
import shutil
import sys
import tempfile
import time

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402
from db.arm_walk_scenario import (safe, start_llama, stop_llama,  # noqa: E402
                                  stream_chat)

FALLBACK = "I cannot find my words."
CANNED_NUDGE = "a word, if you would spare one"   # the probe lever's own opening
MAX_PULSES = 36
# main.PULSE_MIN_GAP_S is 1.5: a nudge pulse sent sooner after another pulse
# is THROTTLED and silently never runs (the first O4b re-run lost 2 of 3).
PULSE_GAP = 1.8
_LLAMAS = []          # every llama-server this run started (stopped in main)
_LLAMA_LOG = [None]   # their log dir (outside the world copies)
ALONE_RX = re.compile(r"\b(alone|private|privately|apart|aside|in confidence|"
                      r"quiet word|between us|your ear|away from)\b", re.I)
EVIDENCE = re.compile(r"\[knock\]|\[opener\]|\[door-parley\]|\[interject\]|"
                      r"\[idle\] .*seek|has found|approach|opener|"
                      r"\[dialogue\]|first word|waits|queued|have it out|"
                      r"\[actor\]|\[search\]|brood", re.I)

WAYS = {
    "O1": "plain errand, the lord alone",
    "O2": "a private reason (her own secret), company in the room",
    "O3": "lines 2-4: DYN_SEEK_MIND in her prompts 1-3, not 4",
    "O4": "two seekers at once (the second must not steal the talk)",
    "O4b": "a knock at his own shut chamber answered mid-talk (opener_turn)",
    "O6": "a willed confrontation into a free lord: an opener walk-up",
}

O1_WHY = ("to tell the lord that rain has got into the grain store and the "
          "barley is spoiling")
O1_REASON = ("The lord should hear of the spoiled barley from me before the "
             "steward makes light of it; he must decide whether to buy grain "
             "before the winter.")
O1_KEYS = ("grain", "barley", "store", "rain", "spoil")

_HOOK = r'''
# SCENARIO-ONLY SEAM (backend/db/opener_live_scenario.py): loaded through
# PYTHONPATH into this scenario's own uvicorn; nothing in the game imports it.
# The nudged seek's decision carries the why/reasoning a model would write.
import importlib.abc
import json
import os
import sys

_STAGE = os.environ.get("OPENER_STAGE_FILE")


def _patch(mod):
    _orig = mod._decide_understudy

    def _decide_understudy(ctx):
        d = _orig(ctx)
        try:
            with open(_STAGE, "r", encoding="utf-8") as f:
                staged = json.load(f)
        except Exception:
            staged = {}
        extra = staged.get(ctx.get("cid") or "")
        if extra:
            d = dict(d)
            d.update(extra)
            print(f"[opener-stage] {ctx.get('name')} decides with the staged "
                  f"why/reasoning")
        return d
    mod._decide_understudy = _decide_understudy


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname != "db.idle_engine":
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

        def exec_module(module, _o=orig):
            _o(module)
            _patch(module)
        spec.loader.exec_module = exec_module
        return spec


sys.meta_path.insert(0, _Finder())
'''


# --------------------------------------------------------------- staging ----

def stage_world(src, work):
    """Copy the world; read the fort, a room chain, adult souls of the fort
    who have met the lord, and the secrets they hold (secret_store)."""
    from db import secret_store
    sh.copy_world(src, work)
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    try:
        pid, fort = ph.world_ids(conn)
        rooms = ph.rows(conn, """
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                  -[:CONTAINS]->(r:LocationNode)
            WHERE b.type = 'Structure' AND r.type = 'Room'
            RETURN r.id, r.name, r.blob""", {"f": fort})
        names = {r[0]: r[1] for r in rooms}
        # The lord in his great hall (where a seeker's belief finds him: in
        # a tower stair the first try's seeker searched 15 rooms and gave
        # up), the seeker one door off, in a room that is no stair.
        from db import sneak_state
        halls = sorted(r for r, n in names.items()
                       if "great hall" in (n or "").lower())
        chain = None
        for hall in halls + sorted(names):
            adj = [r for r in sneak_state._adjacent_rooms(conn, hall)
                   if r in names and names[r] != names[hall]
                   and "stair" not in (names[r] or "").lower()]
            if adj:
                chain = [hall, sorted(adj)[0]]
                break
        # O4b: HIS OWN CHAMBER. A knock is asked only at a door that refuses
        # her (door_locks.door_verdict: privacy, an owner inside) - the great
        # hall refuses no one, so the first run's O4b never knocked. The lord's
        # privacy-3 room (he owns it) refuses every non-owner while he is in it.
        private = None
        for rid, _nm, blob in sorted(rooms):
            try:
                b = (json.loads(blob or "{}") if isinstance(blob, str)
                     else blob) or {}
            except (TypeError, ValueError):
                b = {}
            if int(b.get("privacy") or 0) >= 3 and pid in (
                    b.get("owner_cids") or []):
                adj = [r for r in sneak_state._adjacent_rooms(conn, rid)
                       if r in names and r != rid]
                if adj:
                    adj.sort(key=lambda r: ("stair" in (names[r] or "").lower(),
                                            r))
                    private = [rid, adj[0]]
                    break
        if chain is not None:
            chain = chain + [private]
        res = {r[0] for r in ph.rows(conn, """
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure' RETURN c.id""", {"f": fort})}
        met = {r[0] for r in ph.rows(conn, """
            MATCH (a:Character)-[:HAS_MET]-(p:Character {id: $p})
            RETURN DISTINCT a.id""", {"p": pid})}
        souls = []
        for cid, nm, dob, roles in ph.rows(conn, """
                MATCH (a:Character)
                WHERE coalesce(a.is_placeholder, false) = false
                  AND coalesce(a.is_dead, false) = false
                RETURN a.id, a.name, a.dob, a.roles
                ORDER BY a.id"""):
            if cid not in res or "Player" in (roles or []):
                continue
            try:
                if int(str(dob)[:4]) > 1048:
                    continue                  # adults only (the year is 1066)
            except Exception:
                continue
            souls.append({"cid": cid, "name": nm, "met": cid in met,
                          "role": (roles or [""])[0] if roles else "",
                          # A secret is a deed now (secret_store.read: the
                          # INVOLVED_IN edge), not the old Character.secret.
                          "secrets": secret_store.read(conn, cid)})
    finally:
        ph.close_world(db, conn)
    stmts = [("MATCH (g:GameState) SET g.current_time = 600", {})]
    for s in souls:
        if s["met"]:
            stmts.append(("MATCH (a:Character {id: $a})-[r:OPINION_OF]->"
                          "(b:Character {id: $b}) SET r.score = 60",
                          {"a": s["cid"], "b": pid}))
    sh.stage_cypher(work, stmts)
    return pid, chain, names, souls


def private_picks(souls):
    """(seeker, secret entry, the other party) for souls holding a secret whose
    other party lives in this keep; then secrets with no party here."""
    by = {s["cid"]: s for s in souls}
    two, one = [], []
    for s in souls:
        if not s["met"]:
            continue
        for e in s["secrets"] or []:
            if not (e.get("text") or "").strip():
                continue
            if e.get("with") and e["with"] in by:
                two.append((s, e, by[e["with"]]))
                break
            one.append((s, e, None))
            break
    return two + one


# ------------------------------------------------------------ the client ----

def interject(server, opener=None, defer_word=False):
    """POST /api/parley/interject in the client's shape (BackendAPI.
    parleyInterject sends defer_word, true only when the client HOLDS the
    line for the end of her walk-up)."""
    return safe(server.post, "/api/parley/interject",
                {"deliberate": False, "auto": False, "opener": opener,
                 "defer_word": bool(defer_word)},
                timeout=240.0) or {}


def ask_opener(server, cid, hold=False):
    """openerInActiveParley: ask her first word; up to 2 retries with backoff
    on {spoke: false, retryable} (PLAN_opener N6). `hold`: a walk-up's line is
    held for the end of her walk (core/parley.ts: defer_word, then POST
    /api/parley/opener_shown once shown). -> (result, tries, secs)."""
    t0 = time.monotonic()
    res = {}
    tries = 0
    for tries in range(1, 4):
        res = interject(server, cid, defer_word=hold)
        if res.get("spoke") or not res.get("retryable"):
            break
        time.sleep(1.5 * tries)
    secs = round(time.monotonic() - t0, 1)
    if hold and res.get("spoke") and res.get("turn"):
        res["_shown"] = safe(server.post, "/api/parley/opener_shown",
                             {"cid": cid}) or {}
    return res, tries, secs


def chat_speech(done):
    """The NPC's line from /api/chat/stream's 'done' turn."""
    t = done.get("turn") if isinstance(done.get("turn"), dict) else {}
    return (t.get("speech") or done.get("response") or done.get("text")
            or "")


def parley_names(server):
    """Who is in the talk now, as the pulse reports it (parley_roster)."""
    pr = safe(server.post, "/api/idle/pulse", {}, timeout=90.0) or {}
    return [m.get("name") for m in pr.get("parley_roster") or []]


def room_company(server, exclude=()):
    room = safe(server.room) or {}
    return [n.get("name") for n in room.get("npcs") or []
            if n.get("id") not in exclude]


def ring_files(ring_dir):
    out = []
    for p in glob.glob(os.path.join(ring_dir, "prompt_ring", "prompt_*.txt")):
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                hdr = f.readline()
                body = f.read()
            out.append((os.path.getmtime(p), hdr, body))
        except Exception:
            pass
    return sorted(out)


def her_prompt_since(ring_dir, cid, since):
    """The newest dialogue prompt in the ring for `cid` written after `since`
    (the ring header is "[ts] cid=<cid> name=<name>")."""
    hits = [(m, h, b) for m, h, b in ring_files(ring_dir)
            if m >= since and f"cid={cid} " in h]
    return hits[-1][2] if hits else None


def wait_for_entry(server, cid, rec, ring_dir=None, also_probe=False):
    """Pulse as the client does until /api/room delivers `cid`'s approach.
    Other entry events seen on the way are recorded (and their opener asked,
    as the client would). -> (entry event or None, its monotonic time)."""
    for k in range(1, MAX_PULSES + 1):
        time.sleep(5.2)
        pr = safe(server.post, "/api/idle/pulse", {}, timeout=90.0) or {}
        if pr.get("knock"):
            rec.setdefault("knocks", []).append(pr["knock"])
            return {"knock": pr["knock"]}, time.monotonic()
        room = safe(server.room) or {}
        ev = room.get("entry_event") or {}
        if ev:
            rec.setdefault("entries", []).append(
                {k2: ev.get(k2) for k2 in ("kind", "npc_name", "npc_id",
                                           "opener", "speech", "narration")})
        if ev.get("npc_id") == cid and ev.get("kind") in ("approach", "valet"):
            return ev, time.monotonic()
        if ev.get("opener") and ev.get("npc_id"):
            r, _t, _s = ask_opener(server, ev["npc_id"])
            rec.setdefault("notes", []).append(
                f"another walk-up came first: {ev.get('npc_name')} said "
                f"{((r.get('turn') or {}).get('speech') or '')[:160]!r}")
        if also_probe:
            ip = interject(server)
            if ip.get("spoke"):
                t = ip.get("turn") or {}
                rec.setdefault("probe_turns", []).append(
                    f"{t.get('winner_name')}: {t.get('speech')!r} "
                    f"(unprompted={t.get('unprompted')})")
    return None, time.monotonic()


def stage_seek(server, stage_file, cid, why, reasoning):
    with open(stage_file, "w", encoding="utf-8") as f:
        json.dump({cid: {"why": why, "reasoning": reasoning}}, f)
    time.sleep(PULSE_GAP)      # a pulse inside main.PULSE_MIN_GAP_S is throttled
    return safe(server.nudge, cid, "seek_person")


def reset(server, lord_room):
    safe(server.post, "/api/parley/leave", {})
    safe(server.get, f"/api/dev/teleport/{lord_room}")


def turn_summary(res):
    t = res.get("turn") or {}
    return {"spoke": bool(res.get("spoke")), "speech": t.get("speech") or "",
            "action": t.get("action") or "", "whisper": t.get("whisper"),
            "winner": t.get("winner_name"), "why_not": res.get("why")}


def bug_check(rec, line):
    sp = (line or {}).get("speech") or ""
    if not (line or {}).get("spoke"):
        rec["bugs"].append("SEEKER NEVER SPOKE")
    elif FALLBACK in sp:
        rec["bugs"].append("FALLBACK_SPEECH filed as her line")
    elif CANNED_NUDGE in sp.lower():
        rec["bugs"].append("the lever's canned opening was spoken")
    elif not sp.strip():
        rec["bugs"].append("spoke=true with an EMPTY speech")


# ----------------------------------------------------------------- ways ----

def trial_first_word(server, way, seeker, why, reasoning, lord_room,
                     start_room, company, ring_dir, stage_file, extra=None):
    """O1 / O2 / O3: stage the seek, wait for the walk-up, ask her word."""
    rec = {"way": way, "soul": seeker["name"], "cid": seeker["cid"],
           "why": why, "reasoning": reasoning, "bugs": [], "notes": [],
           "lines": []}
    rec.update(extra or {})
    reset(server, lord_room)
    for c in company:
        safe(server.get, f"/api/dev/bring/{c['cid']}")
    safe(server.get, f"/api/dev/place/{seeker['cid']}/{start_room}")
    log0 = len(server.log_text())
    stage_seek(server, stage_file, seeker["cid"], why, reasoning)
    ev, t_entry = wait_for_entry(server, seeker["cid"], rec)
    if not ev or ev.get("knock"):
        rec["bugs" if not ev else "notes"].append(
            "no walk-up came" if not ev else f"she knocked instead: {ev}")
        rec["evidence"] = _evidence(server, log0, seeker)
        return rec
    rec["entry"] = {k: ev.get(k) for k in ("opener", "speech", "narration")}
    rec["company"] = room_company(server, exclude=(seeker["cid"],))
    since = time.time() - 1
    res, tries, secs = ask_opener(server, seeker["cid"], hold=True)
    rec["secs_to_line"] = round(time.monotonic() - t_entry, 1)
    rec["opener_shown"] = res.get("_shown")
    rec["tries"] = tries
    line = turn_summary(res)
    rec["lines"].append(line)
    rec["prompts"] = [her_prompt_since(ring_dir, seeker["cid"], since)]
    bug_check(rec, line)
    if way == "O3" and line["spoke"]:
        for lord_line in ("I hear you.", "Go on.", "Very well."):
            since = time.time() - 1
            done = safe(stream_chat, server, lord_line, seeker["cid"]) or {}
            txt = chat_speech(done)
            rec["lines"].append({"spoke": bool(txt), "speech": txt,
                                 "lord": lord_line,
                                 "error": done.get("error")})
            rec["prompts"].append(
                her_prompt_since(ring_dir, seeker["cid"], since))
        rec["seek_mind"] = [bool(p and "WHAT YOU CAME WITH" in p)
                            for p in rec["prompts"]]
        rec["entry_reason"] = [bool(p and "HOW YOU CAME INTO THIS TALK" in p)
                               for p in rec["prompts"]]
    p1 = rec["prompts"][0] or ""
    rec["p1_has_mind"] = "WHAT YOU CAME WITH" in p1
    rec["p1_has_why"] = "HOW YOU CAME INTO THIS TALK" in p1
    rec["p1_company_named"] = [n for n in rec.get("company") or []
                               if n and n in p1]
    rec["evidence"] = _evidence(server, log0, seeker)
    return rec


def _evidence(server, log0, *souls):
    new = server.log_text()[log0:]
    keys = [s["name"] for s in souls] + [s["cid"] for s in souls]
    return [ln[:300] for ln in new.splitlines()
            if EVIDENCE.search(ln) and any(k in ln for k in keys)][:25]


def trial_two_seekers(server, a, b, lord_room, start_room, ring_dir,
                      stage_file):
    rec = {"way": "O4a", "soul": f"{a['name']} + {b['name']}", "bugs": [],
           "notes": [], "lines": []}
    reset(server, lord_room)
    for s in (a, b):
        safe(server.get, f"/api/dev/place/{s['cid']}/{start_room}")
    log0 = len(server.log_text())
    with open(stage_file, "w", encoding="utf-8") as f:
        json.dump({a["cid"]: {"why": O1_WHY, "reasoning": O1_REASON},
                   b["cid"]: {"why": "to ask the lord's leave to visit her "
                                     "sister at the next market day",
                              "reasoning": "I have not seen my sister since "
                                           "harvest; the lord grants such "
                                           "leave when asked plainly."}}, f)
    safe(server.nudge, a["cid"], "seek_person")
    time.sleep(1.6)
    safe(server.nudge, b["cid"], "seek_person")
    first = None
    events = []
    t_end = time.monotonic() + 5.2 * MAX_PULSES
    spoke = {}
    while time.monotonic() < t_end:
        time.sleep(5.2)
        pr = safe(server.post, "/api/idle/pulse", {}, timeout=90.0) or {}
        room = safe(server.room) or {}
        ev = room.get("entry_event") or {}
        if ev.get("npc_id") in (a["cid"], b["cid"]):
            events.append(f"entry {ev.get('npc_name')} opener="
                          f"{ev.get('opener')} while_talk_with="
                          f"{first['name'] if first else None} talk="
                          f"{[m.get('name') for m in pr.get('parley_roster') or []]}")
            who = a if ev["npc_id"] == a["cid"] else b
            if first is None:
                first = who
            # The client's walk-up guard (joinsTalk) keeps a second walk-up
            # off a live box; here we ask, as the server must answer it.
            res, tries, secs = ask_opener(server, who["cid"])
            line = turn_summary(res)
            line["who"] = who["name"]
            line["secs"] = secs
            rec["lines"].append(line)
            spoke[who["cid"]] = line
            if who is first:
                # The lord holds the talk with the first: one line to her.
                d = safe(stream_chat, server, "Say on.", who["cid"]) or {}
                rec["lines"].append({"who": who["name"], "lord": "Say on.",
                                     "speech": chat_speech(d),
                                     "spoke": bool(chat_speech(d))})
        else:
            # The client's bare probe while a talk is live (a knock's queued
            # first word plays here).
            ip = interject(server)
            if ip.get("spoke"):
                t = ip.get("turn") or {}
                events.append(f"probe turn {t.get('winner_name')}: "
                              f"{(t.get('speech') or '')[:140]!r}")
                for s in (a, b):
                    if t.get("winner_id") == s["cid"]:
                        spoke[s["cid"]] = turn_summary(ip)
                        rec["lines"].append(dict(turn_summary(ip),
                                                 who=s["name"], via="knock"))
        if pr.get("knock"):
            events.append(f"knock pending: {pr['knock']}")
        if len(spoke) == 2:
            break
    rec["events"] = events
    if first is None:
        rec["bugs"].append("neither seeker arrived")
    for s in (a, b):
        if s["cid"] not in spoke:
            rec["notes"].append(f"{s['name']} did not speak within the "
                                f"window (waiting?)")
    rec["evidence"] = _evidence(server, log0, a, b)
    return rec


def entry_reason_text(prompt):
    """The DYN_ENTRY_REASON paragraph of a prompt, or ''."""
    if not prompt:
        return ""
    i = prompt.find("HOW YOU CAME INTO THIS TALK")
    if i < 0:
        return ""
    j = prompt.find("\n\n", i)
    return prompt[i:(j if j > 0 else i + 600)][:600]


def trial_knock_mid_talk(server, talker, seeker, lord_room, start_room,
                         ring_dir, stage_file):
    """O4b, re-staged: the lord in HIS OWN privacy-3 chamber (a door that
    refuses every non-owner while he is inside - door_locks.door_verdict), in
    a talk with `talker`; the seeker set down in the room next door and sent
    to seek him. Her step into his chamber is refused and she KNOCKS
    (idle_engine._begin_knock) - held outside. The pulse shows the knock; the
    lord answers it as the client does ({id, choice: "answer"}); the answer
    carries `opener_turn`; then her first word (interject {opener})."""
    rec = {"way": "O4b", "soul": f"{seeker['name']} (talk with "
                                 f"{talker['name']})", "bugs": [],
           "notes": [], "lines": []}
    reset(server, lord_room)
    safe(server.get, f"/api/dev/bring/{talker['cid']}")
    pl = safe(server.get, f"/api/dev/place/{seeker['cid']}/{start_room}") or {}
    rec["notes"].append(f"seeker placed next door: {pl.get('ok')} "
                        f"({pl.get('room')})")
    d = safe(stream_chat, server, "Sit with me a while.", talker["cid"]) or {}
    rec["lines"].append({"who": talker["name"], "lord": "Sit with me a while.",
                         "speech": chat_speech(d),
                         "spoke": bool(chat_speech(d))})
    log0 = len(server.log_text())
    stage_seek(server, stage_file, seeker["cid"], O1_WHY, O1_REASON)
    ev, t_kn = wait_for_entry(server, seeker["cid"], rec, also_probe=True)
    if ev and ev.get("knock"):
        kn = ev["knock"]
        rec["knock"] = kn
        since = time.time() - 1
        ans = safe(server.post, "/api/door/knock/answer",
                   {"id": kn.get("id"), "choice": "answer"}, timeout=90.0) or {}
        rec["answer"] = {k: ans.get(k) for k in
                         ("ok", "opener_turn", "at_door", "page_relay",
                          "speech", "narration", "reason", "_err")}
        rec["roster_after_answer"] = [m.get("name") for m in
                                      ans.get("roster") or []]
        # WHO knocked: the id is "knock_<cid>_<minute>" (idle_engine.
        # _begin_knock). Another soul of the house seeking the lord on her
        # own may knock first (the re-run's trials 2-3: Efa Green, Gudrun
        # Brook): then HER first word is asked - the knock path all the same
        # - and the staged errand is not hers to carry.
        knocker = (kn.get("id") or "")[len("knock_"):].rsplit("_", 1)[0]
        rec["knocker_is_staged"] = knocker == seeker["cid"]
        if not rec["knocker_is_staged"]:
            rec["notes"].append(f"the knock was {kn.get('who')}'s ({knocker}),"
                                f" not the staged seeker's")
        if ans.get("opener_turn"):
            t0 = time.monotonic()
            res, tries, secs = ask_opener(server, knocker)
            line = dict(turn_summary(res), who=kn.get("who") or knocker,
                        secs=secs, tries=tries)
            rec["lines"].append(line)
            rec["secs_to_line"] = round(time.monotonic() - t0, 1)
            bug_check(rec, line)
            p1 = her_prompt_since(ring_dir, knocker, since) or ""
            rec["p1_entry_reason"] = entry_reason_text(p1)
            rec["p1_has_why"] = bool(rec["p1_entry_reason"])
            rec["p1_has_mind"] = "WHAT YOU CAME WITH" in p1
            rec["why_carries_errand"] = any(
                k in rec["p1_entry_reason"].lower() for k in O1_KEYS)
        elif ans.get("ok"):
            rec["bugs"].append("answered, but no opener_turn")
        else:
            rec["bugs"].append(f"knock answer refused: {rec['answer']}")
    elif ev:
        rec["notes"].append(f"no knock: she walked up ({ev.get('kind')}, "
                            f"opener={ev.get('opener')})")
        res, tries, secs = ask_opener(server, seeker["cid"])
        line = dict(turn_summary(res), who=seeker["name"], secs=secs)
        rec["lines"].append(line)
        bug_check(rec, line)
    else:
        rec["notes"].append("no knock and no walk-up in the window")
    rec["evidence"] = _evidence(server, log0, seeker, talker)
    return rec


def run_way(way, src, trials, base_work, offset):
    work = os.path.join(base_work, way)
    pid, chain, names, souls = stage_world(src, work)
    met = [s for s in souls if s["met"]]
    if not chain or len(chain) < 2 or len(met) < 4:
        return [{"way": way, "soul": "-", "bugs": ["SETUP FAILED"],
                 "notes": [f"chain={chain} met={len(met)}"], "lines": []}]
    lord_room, start_room, private = chain[0], chain[1], chain[2]
    ring = os.path.join(work, "_prompts")
    hooks = os.path.join(work, "_hooks")
    os.makedirs(hooks, exist_ok=True)
    with open(os.path.join(hooks, "sitecustomize.py"), "w",
              encoding="utf-8") as f:
        f.write(_HOOK)
    stage_file = os.path.join(work, "_stage.json")
    env = {"PYTHONPATH": hooks + os.pathsep + os.environ.get("PYTHONPATH", ""),
           "OPENER_STAGE_FILE": stage_file, "SOVEREIGN_PROMPT_LOG_DIR": ring}
    out = []
    # The model is (re)started for every way: a scenario backend's quit
    # stops the :8080 model it adopted (seen 11-30: O6's boot waited on a
    # dead model after O4b's server closed). The handle is kept and the
    # model stopped at the end (main), never left running.
    _LLAMAS.append(start_llama(_LLAMA_LOG[0]))
    with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=False,
                           extra_env=env) as server:
        server.wait_llama(timeout_s=600.0)
        safe(server.post, "/api/dev/valet/intro", {"done": True, "sweep": True})
        safe(server.get, f"/api/dev/teleport/{lord_room}")
        safe(server.room)
        print(f"[{way}] lord room {names.get(lord_room)}, seekers start in "
              f"{names.get(start_room)}", flush=True)
        if way in ("O1", "O3"):
            for i in range(trials):
                s = met[(offset + i) % len(met)]
                rec = trial_first_word(server, way, s, O1_WHY, O1_REASON,
                                       lord_room, start_room, [], ring,
                                       stage_file)
                out.append(rec)
                _say(rec)
        elif way == "O2":
            picks = private_picks(met)
            used = set()
            for i in range(trials):
                cand = [p for p in picks if p[0]["cid"] not in used]
                if not cand:
                    out.append({"way": way, "soul": "-", "bugs": [],
                                "notes": ["no further soul with a secret"],
                                "lines": []})
                    break
                s, sec, party = cand[0]
                used.add(s["cid"])
                others = [m for m in met if m["cid"] not in
                          (s["cid"], (party or {}).get("cid"))]
                company = ([party] if party else []) + \
                    others[(i * 2) % max(1, len(others)):][:2 if party else 3]
                why = "to lay a private matter before the lord"
                reasoning = (f"I cannot carry this alone any longer: "
                             f"{sec['text'].strip().rstrip('.')}. I mean to "
                             f"tell the lord the truth of it and ask what he "
                             f"will do.")
                rec = trial_first_word(
                    server, way, s, why, reasoning, lord_room, start_room,
                    company, ring, stage_file,
                    extra={"secret": sec.get("text"),
                           "secret_with": (party or {}).get("name"),
                           "staged_company": [c["name"] for c in company]})
                sp = (rec["lines"][0]["speech"] if rec["lines"] else "")
                rec["asked_alone"] = bool(ALONE_RX.search(sp or ""))
                out.append(rec)
                _say(rec)
        elif way == "O4b":
            if not private:
                return [{"way": way, "soul": "-", "bugs": ["SETUP FAILED"],
                         "notes": ["no privacy-3 room of the lord's with a "
                                   "neighbour"], "lines": []}]
            safe(server.get, f"/api/dev/teleport/{private[0]}")
            print(f"[O4b] the lord's own chamber {names.get(private[0])}; "
                  f"seekers knock from {names.get(private[1])}", flush=True)
            for i in range(trials):
                talker = met[(offset + 2 * i) % len(met)]
                seeker = met[(offset + 2 * i + 1) % len(met)]
                rec = trial_knock_mid_talk(server, talker, seeker, private[0],
                                           private[1], ring, stage_file)
                out.append(rec)
                _say(rec)
        elif way == "O6":
            for i in range(trials):
                s = met[(offset + i) % len(met)]
                rec = trial_hostile(server, s, lord_room, start_room, ring,
                                    stage_file)
                out.append(rec)
                _say(rec)
        else:
            for i in range(trials):
                base = offset + i * 3
                a, b, c = (met[(base + j) % len(met)] for j in range(3))
                rec = trial_two_seekers(server, a, b, lord_room, start_room,
                                        ring, stage_file)
                out.append(rec)
                _say(rec)
    return out


O6_WHY = "the wrong of the wages you docked from my pay at Michaelmas"
O6_REASON = ("He docked a third of my wage at Michaelmas for a fault that "
             "was not mine, and said it before the whole hall. I will have "
             "it out with him to his face and see it righted.")


def trial_hostile(server, seeker, lord_room, start_room, ring_dir,
                  stage_file):
    """O6: a WILLED CONFRONTATION into a lord with no talk open. The probe
    lever's confront_person (main: nudge sets ctx player_grudge) runs
    idle_engine._confront_the_lord -> _begin_search(hostile=True) -> walk ->
    _finish_found -> _stage_arrival(cordial=False): a confrontation_beat with
    flags.willed_arrival. /api/room must open it as a walk-up (kind approach,
    opener true, the hostile caption), never the drama walk-in card; her
    first line is then a real turn (interject {opener}, held as the client
    holds a walk-up)."""
    rec = {"way": "O6", "soul": seeker["name"], "cid": seeker["cid"],
           "why": O6_WHY, "reasoning": O6_REASON, "bugs": [], "notes": [],
           "lines": []}
    reset(server, lord_room)
    safe(server.get, f"/api/dev/place/{seeker['cid']}/{start_room}")
    log0 = len(server.log_text())
    with open(stage_file, "w", encoding="utf-8") as f:
        # The lever sets only the intent: the target is the understudy's
        # (the first run's trial 2 confronted "Cerdic Barlow" -> seek:not_here).
        # The staged decision names the lord, as a model's would.
        json.dump({seeker["cid"]: {"why": O6_WHY, "reasoning": O6_REASON,
                                   "target": {"is_player": True,
                                              "name": "the lord"}}}, f)
    time.sleep(PULSE_GAP)
    safe(server.nudge, seeker["cid"], "confront_person")
    ev, t_entry = None, time.monotonic()
    cards = []
    for _k in range(MAX_PULSES):
        time.sleep(5.2)
        safe(server.post, "/api/idle/pulse", {}, timeout=90.0)
        room = safe(server.room) or {}
        e = room.get("entry_event") or {}
        if e:
            rec.setdefault("entries", []).append(
                {k2: e.get(k2) for k2 in ("kind", "npc_name", "npc_id",
                                          "opener", "speech", "narration",
                                          "template")})
        if e and e.get("npc_id") == seeker["cid"]:
            ev, t_entry = e, time.monotonic()
            break
        if e.get("opener") and e.get("npc_id"):
            # Another soul's own walk-up took the free lord first (the first
            # O6 run, trial 2: Efa Green): she is heard, as the client would,
            # and the lord steps out of that talk so the storm can come.
            r, _t, _s = ask_opener(server, e["npc_id"], hold=True)
            rec["notes"].append(
                f"another walk-up came first: {e.get('npc_name')} said "
                f"{((r.get('turn') or {}).get('speech') or '')[:160]!r}; "
                f"the lord left that talk")
            safe(server.post, "/api/parley/leave", {})
        sc = room.get("scene") or room.get("drama") or None
        if sc:
            cards.append(str(sc)[:200])
    if cards:
        rec["notes"].append(f"scene/drama payloads seen: {cards[:3]}")
    if not ev:
        rec["bugs"].append("no hostile arrival came")
        rec["evidence"] = _evidence(server, log0, seeker)
        return rec
    rec["entry"] = {k: ev.get(k) for k in ("kind", "opener", "speech",
                                           "narration")}
    if ev.get("kind") != "approach" or ev.get("opener") is not True:
        rec["bugs"].append(f"hostile arrival not an opener walk-up: "
                           f"kind={ev.get('kind')} opener={ev.get('opener')}")
    rec["company"] = room_company(server, exclude=(seeker["cid"],))
    since = time.time() - 1
    res, tries, secs = ask_opener(server, seeker["cid"], hold=True)
    rec["secs_to_line"] = round(time.monotonic() - t_entry, 1)
    rec["tries"] = tries
    rec["opener_shown"] = res.get("_shown")
    line = turn_summary(res)
    rec["lines"].append(line)
    bug_check(rec, line)
    p1 = her_prompt_since(ring_dir, seeker["cid"], since) or ""
    rec["p1_entry_reason"] = entry_reason_text(p1)
    rec["p1_has_why"] = bool(rec["p1_entry_reason"])
    rec["p1_has_mind"] = "WHAT YOU CAME WITH" in p1
    rec["evidence"] = _evidence(server, log0, seeker)
    return rec


def _say(rec):
    print(f"[{rec['way']}] {rec['soul']}: bugs={rec.get('bugs')} "
          f"lines={[l.get('speech', '')[:100] for l in rec.get('lines') or []]}",
          flush=True)
    if rec["way"] == "O2" and rec.get("lines"):
        print(f"[O2] {rec['soul']} first line, verbatim: "
              f"{rec['lines'][0].get('speech')!r}\n[O2]   room's company: "
              f"{rec.get('company')}", flush=True)


# -------------------------------------------------------------- report ----

def table(results):
    lines = ["| way | soul | spoke | first line (verbatim) | whisper / alone "
             "| secs | DYN in p1 (why/mind) | bugs |",
             "|---|---|---|---|---|---|---|---|"]
    for r in results:
        l0 = (r.get("lines") or [{}])[0] if r["way"] in ("O1", "O2", "O3") \
            else next((l for l in r.get("lines") or [] if not l.get("lord")
                       and l.get("who") != (r.get("soul") or "")), {})
        if r["way"].startswith("O4"):
            l0 = next((l for l in reversed(r.get("lines") or [])
                       if not l.get("lord")), {})
        sp = (l0.get("speech") or "").replace("|", "/").replace("\n", " ")
        wa = f"{l0.get('whisper')} / {r.get('asked_alone', '-')}"
        dyn = (f"{r.get('p1_has_why', '-')}/{r.get('p1_has_mind', '-')}"
               if "p1_has_why" in r else "-")
        if r.get("seek_mind"):
            dyn += f" mind1-4={r['seek_mind']}"
        lines.append(f"| {r['way']} | {r['soul']} | {l0.get('spoke', '-')} "
                     f"| {sp[:220]} | {wa} | {r.get('secs_to_line', l0.get('secs', '-'))} "
                     f"| {dyn} | {'; '.join(r.get('bugs') or []) or '-'} |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ways", default="O1,O2,O3,O4b,O6")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--src", default=os.environ.get("SOVEREIGN_PROBE_SRC_DB")
                    or ph.resolve_src_db(_BACKEND))
    ap.add_argument("--out", default="")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    base = tempfile.mkdtemp(prefix="opener_live_")
    print(f"[scenario] source {a.src}; copies under {base}", flush=True)
    results = []
    # Every model this run starts is stopped at the end (the first run kept
    # no handle, so stop_llama(None) left the last one up).
    llama_log = tempfile.mkdtemp(prefix="opener_llama_")
    _LLAMA_LOG[0] = llama_log
    try:
        for i, way in enumerate([w.strip() for w in a.ways.split(",") if w]):
            try:
                results.extend(run_way(way, a.src, a.trials, base,
                                       i * a.trials))
            except Exception as exc:
                results.append({"way": way, "soul": "-", "lines": [],
                                "bugs": [f"WAY CRASHED: {exc}"[:300]],
                                "notes": []})
            _write(a.out, results)
    finally:
        for proc in _LLAMAS:
            stop_llama(proc)
        shutil.rmtree(llama_log, ignore_errors=True)
        if not a.keep:
            shutil.rmtree(base, ignore_errors=True)
    print("\n" + table(results), flush=True)
    sys.exit(1 if any(r.get("bugs") for r in results) else 0)


def _write(out, results):
    if not out:
        return
    md = ["# The seeker's first word - live results (opener_live_scenario)",
          "", f"Run {time.strftime('%Y-%m-%d %H:%M')}; real local model; one "
          f"world copy and one boot per way.", "",
          "\n".join(f"- {k}: {v}" for k, v in WAYS.items()), "",
          table(results), "", "## Per trial (raw)", ""]
    for r in results:
        md.append(f"### {r['way']} - {r['soul']}")
        for k in ("why", "reasoning", "secret", "secret_with",
                  "staged_company", "company", "entry", "tries",
                  "secs_to_line", "p1_has_why", "p1_has_mind",
                  "p1_company_named", "seek_mind", "entry_reason",
                  "asked_alone", "opener_shown", "talk_before", "knock",
                  "roster_after_answer", "knocker_is_staged", "answer",
                  "p1_entry_reason",
                  "why_carries_errand", "parley_after", "entries",
                  "knocks", "probe_turns", "events"):
            if k in r:
                md.append(f"- {k}: {json.dumps(r[k], ensure_ascii=False)}")
        for l in r.get("lines") or []:
            md.append(f"- line: {json.dumps(l, ensure_ascii=False)}")
        for n in r.get("notes") or []:
            md.append(f"- note: {n}")
        for b in r.get("bugs") or []:
            md.append(f"- **BUG: {b}**")
        md.append("```")
        md.extend(r.get("evidence") or ["(no matching lines)"])
        md.append("```")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write("\n".join(md) + "\n")


if __name__ == "__main__":
    main()
