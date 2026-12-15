"""
Parley streaming probe (#17, #20, #25):
  - #17: post_chat_stream emits `pre_turn` with `walk_self` BEFORE the LLM responds.
  - #20: post_chat_stream emits `pre_turn` with accepted `take` deeds (`phase="before"`),
         non-pending `verdicts`, and `body_state` (stamped `churn`) BEFORE the LLM
         responds, matching `done` stamps; omits `pending` reach offers from `pre_turn`.
  - #25: post_parley_interject_stream emits `speaker` and incremental `delta`s while
         the fake LLM stream is yielding (`opener`, `deliberate`, `auto`), handles
         `FALLBACK_SPEECH` retryably, and handles non-LLM `bare`/empty paths cleanly.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe parley_stream_probe
"""
import asyncio
import json
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import move_engine  # noqa: E402
from db import drama_engine as de, noble_travel, pose_book, probe_harness as ph  # noqa: E402
from db.ages import is_infant  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    return ph.rows(main.conn, q, p)


def parse_sse_frame(raw):
    ev, data = "message", ""
    for line in str(raw).splitlines():
        if line.startswith("event:"):
            ev = line.slice(6).strip() if hasattr(line, "slice") else line[6:].strip()
        elif line.startswith("data:"):
            data += line[5:].strip()
    return ev, (json.loads(data) if data else None)


conn = main.conn
ph.assert_single_identity()
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
_pg = (rows("MATCH (c:Character {id: $p}) RETURN c.gender", {"p": pid}) or [[""]])[0][0] or ""


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) and (_today - dob).days >= 16 * 365
    except Exception:
        return False


_cands = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob, c.gender ORDER BY c.id") if _grown(r[2])]
_cands.sort(key=lambda r: 0 if (r[3] or "") in ("Male", "Female") and (r[3] or "") != _pg else 1)
A, A_NAME = _cands[0][0], _cands[0][1]
B, B_NAME = _cands[1][0], _cands[1][1]
move_engine._write_both(A, ROOM)
move_engine._write_both(B, ROOM)
for _c in (A, B, pid):
    pose_book.release(conn, _c)
main.ensure_has_met(conn, pid, A)
main.ensure_has_met(conn, pid, B)


class _Chunk:
    def __init__(self, d):
        self.choices = [type("Ch", (), {"delta": type("D", (), {"content": d})()})()]


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _FakeStreamAI:
    def __init__(self, payload, gate=None, delta_seen=None, bid_reply=None):
        self.payload = payload
        self.gate = gate
        self.delta_seen = delta_seen
        self.bid_reply = bid_reply
        outer = self

        class _Comp:
            def create(self, **kw):
                if kw.get("stream"):
                    text = json.dumps(outer.payload)

                    def _it():
                        if outer.gate is not None:
                            outer.gate.wait(timeout=10.0)
                        for i in range(0, len(text), 12):
                            if outer.delta_seen is not None and i > 0:
                                outer.delta_seen.set()
                            yield _Chunk(text[i:i + 12])
                    return _it()
                r = outer.bid_reply if outer.bid_reply is not None else outer.payload
                return _Resp(json.dumps(r))

        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def _speech_body(speech="Aye, my lord, I hear you well."):
    return {
        "thought": "t", "acts": [], "speech": speech, "beat": "",
        "feelings": [], "mood": None, "voice": "normal",
        "leave_room": False, "order": None, "resolve": None,
        "order_response": None, "note_to_self": None,
        "stated_facts": {}, "change_clothing": None,
    }


def _collect_stream(resp, gate=None, on_event=None):
    async def _drain():
        events = []
        async for raw in resp.body_iterator:
            text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            ev, data = parse_sse_frame(text)
            events.append((ev, data))
            if on_event:
                on_event(ev, data, gate)
        return events

    return asyncio.run(_drain())


_gates = []
_orig_ai = main.ai_client
_orig_mem = main.generate_single_character_memory
_orig_reck = main.fire_reckoning
try:
    main.generate_single_character_memory = lambda *a, **kw: None
    main.fire_reckoning = lambda **kw: None

    # ---- 1. #17: walk_self arrives in pre_turn BEFORE LLM gate opens --------
    main._clear_parley_state()
    main.active_parley_members = {pid, A}
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    gate1 = threading.Event()
    _gates.append(gate1)
    main.ai_client = _FakeStreamAI(_speech_body(), gate=gate1)
    pre_before_gate1 = [False]

    def _on_ev1(ev, data, g):
        if ev == "pre_turn":
            pre_before_gate1[0] = not g.is_set()
            g.set()

    evs1 = _collect_stream(
        main.post_chat_stream(main.ChatRequest(
            message="", whisper_toggle=False, to_npc=A,
            tokens=[{"verb": "walk", "point": {"x": 1.0, "z": 1.5, "via": "floor"}}])),
        gate=gate1, on_event=_on_ev1)
    gate1.set()
    pre1 = next((d for e, d in evs1 if e == "pre_turn"), None)
    done1 = next((d for e, d in evs1 if e == "done"), None)
    check("17a. pre_turn with walk_self arrives before LLM gate opens",
          pre_before_gate1[0] and isinstance(pre1, dict)
          and isinstance(pre1.get("walk_self"), dict)
          and pre1["walk_self"].get("point") is not None, str(pre1))
    check("17b. stream still ends with normal done payload",
          isinstance(done1, dict) and done1.get("turn", {}).get("speech"), str(done1))

    # ---- 1c/1d/1e. #17: walk_self epoch bump on pre_turn, speaker, and stream
    class _FailIfCalledAI:
        def __init__(self, msg):
            class _Comp:
                def create(self, **kw):
                    raise AssertionError(msg)
            self.chat = type("C", (), {"completions": _Comp()})()

    for _hook_attr, _label in (("pre_turn_sink", "17c"), ("speaker_sink", "17d")):
        main._clear_parley_state()
        main.session_history.clear()
        main.active_parley_members = {pid, A}
        main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
        main.ai_client = _FailIfCalledAI(f"{_label} must short-circuit before LLM")
        setattr(main._DLG_STREAM, _hook_attr, lambda _p: main._clear_parley_state())
        try:
            _res_s = main.post_chat_turn(main.ChatRequest(
                message="", whisper_toggle=False, to_npc=A,
                tokens=[{"verb": "walk", "point": {"x": 1.0, "z": 1.5, "via": "floor"}}]))
        finally:
            setattr(main._DLG_STREAM, _hook_attr, None)
        _npc_spoke = any(h[0] == A_NAME for h in main.session_history)
        _hist_ok = (len(main.session_history) == 0) if _hook_attr == "pre_turn_sink" else (not _npc_spoke)
        check(f"{_label}. walk_self epoch bump during {_hook_attr} short-circuits stale before LLM without NPC history leak",
              isinstance(_res_s, dict) and _res_s.get("stale") is True
              and _res_s.get("settled") is True and _res_s.get("ended") is True
              and _res_s.get("turn") is None and not main.active_parley_members
              and _hist_ok,
              f"res={_res_s} mem={main.active_parley_members} hist={main.session_history}")

    main._clear_parley_state()
    main.active_parley_members = {pid, A}
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    gate_e = threading.Event()
    _gates.append(gate_e)
    main.ai_client = _FakeStreamAI(_speech_body("Should not be spoken after stale walk_self."), gate=gate_e)

    def _on_ev_e(ev, data, g):
        if ev == "pre_turn":
            main._clear_parley_state()
            g.set()

    _evs_e = _collect_stream(
        main.post_chat_stream(main.ChatRequest(
            message="", whisper_toggle=False, to_npc=A,
            tokens=[{"verb": "walk", "point": {"x": 1.0, "z": 1.5, "via": "floor"}}])),
        gate=gate_e, on_event=_on_ev_e)
    gate_e.set()
    _done_e = next((d for e, d in _evs_e if e == "done"), None)
    check("17e. post_chat_stream walk_self epoch bump mid-stream emits stale settled ended without turn or history leak",
          isinstance(_done_e, dict) and _done_e.get("stale") is True
          and _done_e.get("settled") is True and _done_e.get("ended") is True
          and _done_e.get("turn") is None
          and not any("Should not be spoken" in str(h) for h in main.session_history),
          f"done={_done_e} hist={main.session_history}")

    # ---- 2. #20: accepted take hug -> pre_turn deeds/verdicts/body_state ----
    main._clear_parley_state()
    main.active_parley_members = {pid, A}
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main._pending_reach["offer"] = {
        "verb": "hug", "from_cid": A, "from_name": A_NAME,
        "offered_at": de.now_abs(conn),
    }
    gate2 = threading.Event()
    _gates.append(gate2)
    main.ai_client = _FakeStreamAI(_speech_body(), gate=gate2)
    pre_before_gate2 = [False]

    def _on_ev2(ev, data, g):
        if ev == "pre_turn":
            pre_before_gate2[0] = not g.is_set()
            g.set()

    evs2 = _collect_stream(
        main.post_chat_stream(main.ChatRequest(
            message="", whisper_toggle=False, to_npc=A,
            tokens=[{"verb": "take", "target_cid": A}])),
        gate=gate2, on_event=_on_ev2)
    gate2.set()
    pre2 = next((d for e, d in evs2 if e == "pre_turn"), None)
    done2 = next((d for e, d in evs2 if e == "done"), None)
    _pre_churn_ids = [next(iter(s.values())).get("churn")
                      for s in ((pre2 or {}).get("body_state") or {}).get("churn") or []]
    _done_bs = ((done2 or {}).get("turn") or {}).get("body_state") or (done2 or {}).get("body_state") or {}
    _done_churn_ids = [next(iter(s.values())).get("churn")
                       for s in _done_bs.get("churn") or []]
    check("20a. pre_turn emits accepted take deeds(phase=before), verdicts, body_state before LLM",
          pre_before_gate2[0] and isinstance(pre2, dict)
          and bool(pre2.get("deeds")) and all(d.get("phase") == "before" for d in pre2["deeds"])
          and any(v.get("outcome") == "accepted" for v in (pre2.get("verdicts") or []))
          and bool(_pre_churn_ids), str(pre2))
    check("20b. pre_turn body_state churn IDs match done payload without re-stamping",
          set(_pre_churn_ids) <= set(_done_churn_ids) and len(_pre_churn_ids) == len(_done_churn_ids),
          f"pre={_pre_churn_ids} done={_done_churn_ids}")

    # Negative: pending offer verdict must NOT appear in pre_turn.
    main._clear_parley_state()
    main.active_parley_members = {pid, A}
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.ai_client = _FakeStreamAI(_speech_body())
    evs2n = _collect_stream(main.post_chat_stream(main.ChatRequest(
        message="", whisper_toggle=False, to_npc=A,
        tokens=[{"verb": "hug", "target_cid": A}])))
    pre2n = next((d for e, d in evs2n if e == "pre_turn"), None)
    check("20c. pending offer verdict is omitted from pre_turn",
          pre2n is None or not any(v.get("outcome") == "pending" for v in (pre2n.get("verdicts") or [])),
          str(pre2n))

    # ---- 3. #25: /api/parley/interject/stream (opener, deliberate, fallback, bare)
    main._clear_parley_state()
    main.active_parley_members = {pid, A}
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.ai_client = _FakeStreamAI(_speech_body("Good morrow, my lord, I sought you out."))
    evs3 = _collect_stream(main.post_parley_interject_stream(main.InterjectRequest(opener=A)))
    tags3 = [e for e, _ in evs3]
    deltas3 = "".join(d for e, d in evs3 if e == "delta")
    done3 = next((d for e, d in evs3 if e == "done"), None)
    check("25a. opener streams speaker -> deltas -> done",
          "speaker" in tags3 and "delta" in tags3 and tags3.index("speaker") < tags3.index("delta")
          and "Good morrow" in deltas3 and isinstance(done3, dict) and done3.get("spoke") is True,
          f"tags={tags3} deltas={deltas3!r}")

    # Deliberate yield in multi-person parley.
    main._clear_parley_state()
    pname = rows("MATCH (c:Character {id: $p}) RETURN c.name", {"p": pid})[0][0]
    main.session_history.append((pname, "What say you both?"))
    main.active_parley_members = {pid, A, B}
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.ai_client = _FakeStreamAI(
        _speech_body("Then hear my counsel plainly."),
        bid_reply={A_NAME: {"bid": 8, "interrupt": False, "motive": "answer"},
                   B_NAME: {"bid": 2, "interrupt": False, "motive": "listen"}})
    evs3d = _collect_stream(main.post_parley_interject_stream(main.InterjectRequest(deliberate=True)))
    deltas3d = "".join(d for e, d in evs3d if e == "delta")
    done3d = next((d for e, d in evs3d if e == "done"), None)
    check("25b. deliberate yield streams speaker + deltas + spoke=True",
          "speaker" in [e for e, _ in evs3d] and "hear my counsel" in deltas3d
          and isinstance(done3d, dict) and done3d.get("spoke") is True, str(evs3d))

    # Opener FALLBACK_SPEECH returns retryable=True cleanly.
    main._clear_parley_state()
    main.active_parley_members = {pid, A}
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.ai_client = _FakeStreamAI(_speech_body(main.FALLBACK_SPEECH))
    evs3f = _collect_stream(main.post_parley_interject_stream(main.InterjectRequest(opener=A)))
    done3f = next((d for e, d in evs3f if e == "done"), None)
    check("25c. opener FALLBACK_SPEECH yields spoke=False, retryable=True",
          isinstance(done3f, dict) and done3f.get("spoke") is False
          and done3f.get("retryable") is True, str(done3f))

    # Bare mode with nothing queued yields done spoke=False cleanly.
    evs3b = _collect_stream(main.post_parley_interject_stream(main.InterjectRequest()))
    done3b = next((d for e, d in evs3b if e == "done"), None)
    check("25d. bare interject stream with nothing queued returns spoke=False",
          isinstance(done3b, dict) and done3b.get("spoke") is False, str(done3b))
finally:
    for _g in _gates:
        _g.set()
    main.world_manager.wait_for_drain()
    main._clear_parley_state()
    main.ai_client = _orig_ai
    main.generate_single_character_memory = _orig_mem
    main.fire_reckoning = _orig_reck

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
