"""
THE CONDUCTOR, PHASE 3 - BUBBLES, NOT PANELS (plans/conductor.md), pinned.

The user, 2026-10-06: "I'm not sure I actually like the 4 free lines thing or the
dialogue box that opens ... Maybe do away with it completely, and simply have the
speech appear as speech bubbles above people's heads - only have a join parley
button on the speech bubble itself."

  A. NO FREEZE, NO BILL. A scene the lord is standing in front of keeps producing
     lines on successive PULSES (the real pump, the real pipeline) - it does not
     stop after four - while the world clock stands exactly where it was: he is
     billed no game minutes for what he overhears. The scene carries no gate.
  B. THE BUBBLE PAYLOAD. Every line he hears rides the pulse (`scene_talk`): the
     exchange key, the speaker's id (for placement), the text, the whisper flag,
     and whether a Join button belongs on it. Names are the LORD's labels, the
     same ones the room's ear masks with. A pulse with nothing new carries none.
  C. A WHISPERED LINE reaches the client as the VEIL ("*They lean close, voices
     too low to catch.*") with the whisper flag - the true words are nowhere in
     the pulse response.
  D. JOINABLE, AND THE DOOR. `joinable` is true for a live talk in his room with
     nobody walking and no parley of his own open; false otherwise. The join door
     (/api/scene/join) refuses a stale click on the same truth (his own parley,
     a walk, the wrong soul, another room), and when it opens, it costs the one
     minute of stepping in and nothing else.
  E. THE END. A talk he was hearing that closes is reported (`over`) so the
     client can take the Join away - after the farewell, which is still carried.
  F. /api/scene/listen STILL ANSWERS: an inert no-op that advances no line,
     buys no minute and starts no job.
  G. NO WATCHED/UNWATCHED PACING. The pulse throttle is the same whether or not
     the lord is in the scene's room (the `_blasting` exemption is gone).

No real LLM: a fake client. Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe scene_bubble_probe
"""
import json
import os
import sys
import threading
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

import parley_session as ps  # noqa: E402
import tick_engine  # noqa: E402
import world_clock  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import conductor  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import romance_engine as rom  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


fort, _n = pick_fort(conn)
if not fort:
    print("SKIP: no staffed fort with plan rooms in this world.")
    sys.exit(0)
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
player_id = prow[0][0]
chain = ph.fort_room_chain(conn, fort, want=2)
if not chain or len(chain) < 2:
    print("SKIP: no two connected rooms in this fort.")
    sys.exit(0)
R0, R_FAR = chain[0], chain[-1]

ph.set_clock(conn, 11 * 60)             # mid-morning, everyone awake
roster = de._load_roster(conn, fort)
cands = [m for m in roster if not m["is_placeholder"]
         and m["cid"] != player_id and not m.get("is_player")]
souls = []
for m in cands:
    if npc_scene._fit_to_speak(conn, m["cid"]):
        souls.append(m)
    if len(souls) == 2:
        break
if len(souls) < 2:
    print("SKIP: fewer than two enriched souls fit to speak.")
    sys.exit(0)
SA = {"cid": souls[0]["cid"], "name": souls[0]["name"]}
SB = {"cid": souls[1]["cid"], "name": souls[1]["name"]}
A, B = SA["cid"], SB["cid"]
KEY = f"{A}|{B}"
locations = main.character_locations
print(f"[probe] fort {fort}\n  rooms: {R0} / {R_FAR}\n"
      f"  souls: {SA['name']} (mover), {SB['name']}")

SENTENCES = [
    "Aye, the hour is late and the cellars are cold.",
    "Cold enough to crack a tankard, if you ask the steward.",
    "The steward asks nobody, and counts everything twice.",
    "Then he will have counted the candles short again.",
    "Short by two, and he blames the chandler's boy.",
    "A boy who sleeps in the loft above the brewhouse.",
    "Where the barley sacks keep the draught out nicely.",
    "I would not trade a bed there for the hall's best rushes.",
    "You would, if the rushes were dry for once.",
    "Dry rushes are a tale the old women tell at Candlemas.",
    "And a good tale, since nobody has seen the like.",
    "Hush now, the bell is going for the evening office.",
]


# --- the fake model --------------------------------------------------------------
class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _Resp:
    def __init__(self, content):
        self.choices = [types.SimpleNamespace(message=_Msg(content))]
        self.usage = None


class FakeClient:
    """Answers every request in the right SHAPE: an idle decision (brood), or a
    parley turn (the next distinct sentence). `whisper_for(n)` says whether the
    n-th line is spoken low."""

    def __init__(self):
        self.lock = threading.Lock()
        self.n_lines = 0
        self.whisper_for = None
        self.texts = {}             # n -> the text said
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        msgs = kw.get("messages") or []
        sysm = (msgs[0].get("content") if msgs else "") or ""
        kind = ("decision" if ie.IDLE_STATIC_RULES[:80] in sysm
                else "referee" if "REFEREE" in sysm[:80]
                else "dialogue" if kw.get("max_tokens") == 900 else "other")
        if kind == "other":
            raise RuntimeError("no model in a probe")
        if kind == "decision":
            body = {"reasoning": "probe", "intent": "brood", "target": None,
                    "doing": "stares at the wall", "again_min": 5}
        else:
            with self.lock:
                self.n_lines += 1
                n = self.n_lines
            text = SENTENCES[(n - 1) % len(SENTENCES)]
            self.texts[n] = text
            body = {"thought": "probe", "action": "", "speech": text,
                    "stated_facts": {}, "leave_room": False,
                    "whisper": bool(self.whisper_for and self.whisper_for(n))}
        return _Resp(json.dumps(body))


fake = FakeClient()

# --- stand-ins: the reckoning and the memory writers cost model calls -----------
_orig = {
    "reck": main.fire_reckoning,
    "mem": main.generate_single_character_memory,
    "parley": getattr(main, "active_parley_members", set()),
    "ai": getattr(main, "ai_client", None),
    "pq": ie.priority_queue,
    "date_due": rom.date_due,
}
from db import order_engine as _oe_orig  # noqa: E402
_orig["active_order"] = _oe_orig.active_order
from db import door_locks as _dl  # noqa: E402
from db import post_engine as _pe  # noqa: E402
_orig["mail"] = _pe.souls_with_unanswered_mail
_orig_shut = _dl.shut_in


def league_off():
    """Nobody of import can act: only the scene takes the slot."""
    ie.priority_queue = lambda *a, **k: []
    _pe.souls_with_unanswered_mail = lambda *a, **k: {}
    rom.date_due = lambda *a, **k: None


def league_on():
    ie.priority_queue = _orig["pq"]
    _pe.souls_with_unanswered_mail = _orig["mail"]
    rom.date_due = _orig["date_due"]


def wait_until(fn, timeout=20.0, step=0.02):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        try:
            if fn():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


def reset():
    wait_until(lambda: not tick_engine._ambient_busy, 15)
    npc_scene.drop_job("probe reset")
    npc_scene._scene = None
    del npc_scene._talk["lines"][:]
    del npc_scene._talk["over"][:]
    ps.release_background()
    ie._notes.clear()
    del ie._pending_decisions[:]
    ie._llm_inflight["cid"] = None
    ie._paused["on"] = False
    conductor.reset()
    main.active_parley_members = set()
    for c in (A, B):
        locations[c] = R0
    locations[player_id] = R0           # the lord IS in their room, here
    fake.whisper_for = None


def open_scene(opening=None, tone=None):
    ok = npc_scene.open_scene(conn, fort, SA, SB, R0, de.now_abs(conn),
                              opening=opening, reason="probe", tone=tone,
                              locations=locations)
    sc_ = npc_scene.live()
    if sc_ is not None:
        sc_["labels"] = {}               # a known pair: nothing varies
        sc_["sess"].label_maps = {}
    return ok, sc_


def http_pulse():
    """One idle pulse as the client sends it, answered only after the job in
    flight (if any) has finished - so each pulse commits the line before it."""
    job = npc_scene.pending_job()
    if job is not None and job.started:
        wait_until(lambda: job.done, 20)
    main._last_pulse["t"] = 0.0
    return main.idle_pulse(main.IdlePulseRequest())


def pulses(n, sink):
    for _ in range(n):
        r = http_pulse()
        if r.get("scene_talk"):
            sink.append(r["scene_talk"])
        yield r


try:
    main.fire_reckoning = lambda **kw: None
    main.generate_single_character_memory = lambda *a, **kw: None
    _dl.shut_in = lambda *a, **kw: False          # the door law is not on trial
    main.ai_client = fake
    from db import order_engine as _oe  # noqa: E402
    _oe.active_order = lambda *a, **k: None       # an obedience turn eats a pulse

    # =======================================================================
    # A. NO FREEZE, NO BILL
    # =======================================================================
    print("\n--- A. a talk in front of the lord runs on; his clock stands still ---")
    reset()
    league_off()
    ok, sc = open_scene(opening="Well met, and late.")
    check("A0 the stage: a scene is open, the lord stands in its room",
          ok and sc is not None and locations[player_id] == sc["room"])
    clock0 = de.now_abs(conn)
    talks = []
    for _r in pulses(9, talks):
        pass
    check("A1 the lines keep coming on successive pulses with the lord in the "
          "room - eight of them, where the old gate stopped at four",
          len(sc["lines"]) >= 8, f"{len(sc['lines'])} lines: {sc['lines']}")
    check("A2 ...and the world clock never moved: he is billed no game "
          "minutes for what he overhears",
          de.now_abs(conn) == clock0, f"{clock0} -> {de.now_abs(conn)}")
    check("A3 ...and the scene carries no gate at all",
          "beat_min" not in sc and "heard_n" not in sc and not any(
              hasattr(npc_scene, n) for n in (
                  "due", "parked_on_player", "FREE_HEARD_LINES",
                  "MINUTES_PER_HEARD_LINE", "new_hearing_window",
                  "pop_heard_flag")))

    # =======================================================================
    # B. THE BUBBLE PAYLOAD
    # =======================================================================
    print("\n--- B. what the pulse carries for a bubble ---")
    flat = [ln for t in talks for ln in t["lines"]]
    check("B1 every line he heard was carried to the client, once, in order "
          "(the opening included)",
          [ln["text"] for ln in flat] == sc["lines"],
          f"{[ln['text'] for ln in flat]} vs {sc['lines']}")
    check("B2 each line names its speaker's id (for placement) - the mover "
          "opened, they alternate",
          [ln["cid"] for ln in flat] == [A if i % 2 == 0 else B
                                         for i in range(len(flat))],
          str([ln["cid"] for ln in flat]))
    check("B3 each payload carries the exchange key and is joinable (live, in "
          "his room, nobody walking, no parley of his own)",
          all(t["key"] == KEY and t["joinable"] is True for t in talks),
          str([(t["key"], t["joinable"]) for t in talks]))
    check("B4 ...and the shape is exactly what the client reads",
          all(set(ln) == {"cid", "name", "text", "whisper"}
              and ln["whisper"] is False for ln in flat))
    ex = npc_scene.room_exchange(R0, conn=conn, player_id=player_id)
    mask = {A: ex["a"]["name"], B: ex["b"]["name"]}
    check("B5 names are the LORD's labels - the very ones the room's ear "
          "masks with",
          all(ln["name"] == mask[ln["cid"]] for ln in flat),
          f"{[(ln['cid'][:6], ln['name']) for ln in flat][:2]} vs {mask}")
    fake_job_busy = threading.Event()
    r_quiet = None
    # hold the model so the next pulse can only find a job in flight
    _orig_create = fake.chat.completions.create

    def _slow_create(**kw):
        fake_job_busy.wait(30)
        return _orig_create(**kw)

    fake.chat.completions.create = _slow_create
    http_pulse()                                    # commits, starts a held job
    del npc_scene._talk["lines"][:]
    main._last_pulse["t"] = 0.0
    r_quiet = main.idle_pulse(main.IdlePulseRequest())
    check("B6 ...a pulse that finds only a job in flight carries none",
          "scene_talk" not in r_quiet, str(r_quiet.get("scene_talk")))
    fake_job_busy.set()
    fake.chat.completions.create = _orig_create
    wait_until(lambda: (npc_scene.pending_job() is None
                        or npc_scene.pending_job().done), 20)

    # =======================================================================
    # C. A WHISPERED LINE IS THE VEIL
    # =======================================================================
    print("\n--- C. whispered lines reach the client veiled ---")
    reset()
    league_off()
    ok, sc = open_scene(opening="A word, if you would.")
    n0 = fake.n_lines
    fake.whisper_for = lambda n: n == n0 + 2        # the second generated line
    talks_c, resp_c = [], []
    for r in pulses(6, talks_c):
        resp_c.append(r)
    spoken = [fake.texts[n] for n in sorted(fake.texts) if n > n0]
    low_i = [i for i, low in enumerate(sc["line_low"]) if low]
    check("C0 the stage: exactly one line was spoken low, and it is the true "
          "one in the transcript",
          len(low_i) == 1 and sc["lines"][low_i[0]] == fake.texts[n0 + 2],
          f"low={low_i} lines={sc['lines']}")
    flat_c = [ln for t in talks_c for ln in t["lines"]]
    veiled = [ln for ln in flat_c if ln["whisper"]]
    check("C1 that line reached the client as the veil, with the whisper flag",
          len(veiled) == 1 and veiled[0]["text"] == npc_scene.LOW_VEIL
          and npc_scene.LOW_VEIL == "*They lean close, voices too low to catch.*",
          str(veiled))
    check("C2 ...and the true words are nowhere in ANY pulse response",
          all(fake.texts[n0 + 2] not in json.dumps(r, default=str)
              for r in resp_c))
    check("C3 ...while every other line came through plain, in order",
          [ln["text"] for ln in flat_c if not ln["whisper"]]
          == [t for i, t in enumerate(sc["lines"]) if i not in low_i],
          str([ln["text"] for ln in flat_c]))
    check("C4 ...and the veil hangs on the SPEAKER of the whispered line",
          veiled and veiled[0]["cid"] == sc["line_by"][low_i[0]])

    # =======================================================================
    # D. JOINABLE, AND THE JOIN DOOR
    # =======================================================================
    print("\n--- D. the join door, and when a Join belongs on a bubble ---")
    reset()
    league_off()
    ok, sc_d = open_scene(opening="Well met, and late.")
    http_pulse()               # the mechanical opening: the scene takes the floor
    del npc_scene._talk["lines"][:]

    def _refused(**kw):
        try:
            main.post_scene_join(main.SceneJoinRequest(**kw))
        except HTTPException as e:
            return e.status_code, str(e.detail)
        return None, ""

    def _fresh_pop(**over):
        """Queue the scene's last line afresh and pop it, as the pulse does."""
        del npc_scene._talk["lines"][:]
        npc_scene._hear(conn, sc_d, True, player_id)
        return npc_scene.pop_scene_talk(player_id, locations)

    # D1: his own parley is open
    main.active_parley_members = {player_id, "probe_parley_npc"}
    t_p = _fresh_pop()
    code, detail = _refused()
    check("D1 under his own parley the bubble carries no Join...",
          t_p is not None and t_p["joinable"] is False, str(t_p))
    check("D2 ...and a stale click on the door is refused (409), the scene "
          "untouched and his parley as it was",
          code == 409 and "already in a conversation" in detail
          and npc_scene.live() is sc_d
          and main.active_parley_members == {player_id, "probe_parley_npc"},
          f"{code} {detail}")
    main.active_parley_members = set()
    # D3: they are walking
    sc_d["walk"] = {"leader": A, "follower": B, "to": R_FAR, "name": "x"}
    t_w = _fresh_pop()
    code, detail = _refused()
    check("D3 a walking scene offers no Join, and the door says they have "
          "walked on",
          t_w is not None and t_w["joinable"] is False
          and code == 409 and "walked on" in detail, f"{t_w} {code} {detail}")
    sc_d["walk"] = None
    # D4: the lord is in another room
    locations[player_id] = "probe_lord_elsewhere"
    t_e = _fresh_pop()
    code, detail = _refused()
    check("D4 from another room neither the payload nor the door has a Join "
          "for him",
          t_e is not None and t_e["joinable"] is False
          and code == 409 and "not in the room" in detail,
          f"{t_e} {code} {detail}")
    locations[player_id] = R0
    # D5: a soul who is not in that conversation
    code, detail = _refused(npc_id="probe_not_in_this_talk")
    check("D5 the door refuses a soul who is not part of the conversation "
          "(404)", code == 404, f"{code} {detail}")
    # D6: all clear
    t_ok = _fresh_pop()
    check("D6 live, in his room, nobody walking, no parley of his own: the "
          "bubble carries a Join",
          t_ok is not None and t_ok["joinable"] is True and t_ok["key"] == KEY,
          str(t_ok))

    # D6b: a walk that BEGINS takes the Join off the bubble at once - the door
    # refuses a walking scene, and a walk files only a stage direction (no line
    # for a fresh payload to ride), so the pulse is told the exchange is over.
    _t0 = de.now_abs(conn)
    del npc_scene._talk["over"][:]
    v_walk = npc_scene._begin_walk(
        conn, fort, sc_d, {"by": A, "to": R_FAR, "name": "the far room"},
        locations, player_id, _t0)
    t_walk = npc_scene.pop_scene_talk(player_id, locations)
    check("D6b a walk that begins tells the pulse the exchange is over - no "
          "Join stays up on a bubble they are walking away from",
          v_walk == "scene:walk" and t_walk is not None
          and t_walk.get("over") == [KEY] and t_walk["lines"] == []
          and t_walk["joinable"] is False, f"{v_walk} {t_walk}")
    for _c in (A, B):                        # put them back: no walk under way
        npc_scene._drop_walk_goto(conn, _c, _t0, arrived=False)
    sc_d["walk"] = None

    # =======================================================================
    # F. /api/scene/listen STILL ANSWERS - and does nothing
    # =======================================================================
    print("\n--- F. the retired listen door ---")
    n_lines = len(sc_d["lines"])
    clock_f = de.now_abs(conn)
    r_l = main.post_scene_listen()
    check("F1 it answers, in the shape it always did, and says it did nothing",
          r_l.get("listened") is False and r_l.get("over") is False
          and isinstance(r_l.get("reason"), str), str(r_l))
    check("F2 ...it advanced no line, bought no minute and started no job",
          len(sc_d["lines"]) == n_lines and de.now_abs(conn) == clock_f
          and npc_scene.pending_job() is None and npc_scene.live() is sc_d)

    # =======================================================================
    # G. THE SAME PACE, WATCHED OR NOT
    # =======================================================================
    print("\n--- G. no watched/unwatched difference in the pulse throttle ---")
    main._last_pulse["t"] = time.monotonic()
    r_in = main.idle_pulse(main.IdlePulseRequest())
    locations[player_id] = "probe_lord_elsewhere"
    main._last_pulse["t"] = time.monotonic()
    r_out = main.idle_pulse(main.IdlePulseRequest())
    locations[player_id] = R0
    check("G1 a second pulse inside the floor is throttled whether the lord "
          "stands in the scene's room or not (an unwatched scene is no "
          "longer exempt)",
          r_in.get("throttled") is True and r_out.get("throttled") is True,
          f"in={r_in.get('throttled')} out={r_out.get('throttled')}")

    # =======================================================================
    # E. THE END OF A TALK HE WAS HEARING
    # =======================================================================
    print("\n--- E. a talk he heard that closes is reported ---")
    del npc_scene._talk["lines"][:]
    del npc_scene._talk["over"][:]
    npc_scene.close("the probe ended it")
    r_e = http_pulse()
    te = r_e.get("scene_talk")
    check("E1 the next pulse says the exchange is over - no lines, nothing "
          "joinable, the key in `over`",
          te is not None and te.get("over") == [KEY] and te["lines"] == []
          and te["joinable"] is False, str(te))
    r_e2 = http_pulse()
    check("E2 ...once only", "scene_talk" not in r_e2, str(r_e2.get("scene_talk")))

    # =======================================================================
    # D (cont.). STEPPING IN - last, it moves the lord into a parley
    # =======================================================================
    print("\n--- D7. stepping in costs the one minute and nothing else ---")
    reset()
    league_off()
    ok, sc = open_scene(opening="Well met, and late.")
    talks_j = []
    for _r in pulses(4, talks_j):
        pass
    n_carried = len(sc["sess"].history)
    clock_j = de.now_abs(conn)
    try:
        res = main.post_scene_join(main.SceneJoinRequest(npc_id=A))
    except Exception as exc:
        res = {"error": repr(exc)}
    check("D7 the join door opens: both souls and the lord stand in a parley "
          "of his, the scene closed, their words carried across",
          res.get("joined") is True
          and main.active_parley_members == {player_id, A, B}
          and npc_scene.live() is None
          and res.get("carried_lines") == n_carried
          and {m["cid"] for m in res.get("members", [])} == {A, B}, str(res)[:300])
    check("D8 ...and it cost him exactly the one minute of stepping in",
          de.now_abs(conn) - clock_j == world_clock.MINUTES_PER_LISTEN,
          f"{clock_j} -> {de.now_abs(conn)}")
    t_j = npc_scene.pop_scene_talk(player_id, locations)
    check("D9 ...and the pulse reports the exchange over, so the bubbles' Join "
          "goes",
          t_j is not None and KEY in (t_j.get("over") or [])
          and t_j["joinable"] is False, str(t_j))

    # =======================================================================
    # D10. WALKING IN LATE (bug 10-31): what was said before he came is not his
    # =======================================================================
    print("\n--- D10. a late join carries only the lines he was there for ---")
    from db import when as _wh
    reset()
    league_off()
    locations[player_id] = R_FAR         # elsewhere while they talk
    ok, sc = open_scene(opening="Well met, and late.")
    for _r in pulses(3, []):
        pass
    n_before = len(sc["sess"].history)
    locations[player_id] = R0            # he walks in
    for _r in pulses(2, []):
        pass
    n_all = len(sc["sess"].history)
    try:
        res = main.post_scene_join(main.SceneJoinRequest(npc_id=A))
    except Exception as exc:
        res = {"error": repr(exc)}
    flags = [l.get("heard") for l in res.get("lines", [])]
    check("D10a the scene held lines said before and after his arrival",
          0 < n_before < n_all and len(flags) == n_all, f"{n_before} {n_all} {flags}")
    check("D10b lines said while he was elsewhere come back heard=false, "
          "lines said once he stood there heard=true",
          bool(flags[:n_before]) and not any(flags[:n_before])
          and bool(flags[n_before:]) and all(flags[n_before:]), str(flags))
    hs = _wh.heard_only(main.session_history[-n_all:], player_id)
    check("D10c heard_only(session_history, lord) drops the unheard lines "
          "and keeps the rest",
          len(hs) == n_all - n_before, f"{len(hs)} of {n_all}, before={n_before}")
    check("D10d ...while both NPCs' prompts keep the whole talk",
          all(len(_wh.heard_only(main.session_history[-n_all:], c)) == n_all
              for c in (A, B)), "")

    # =======================================================================
    # D11. JOINING A WHISPER (bug 20261120-223122): he stood beside it, so he
    # saw the lean-in - the veil, never the words, and he is no hearer of it.
    # =======================================================================
    print("\n--- D11. a whispered talk he joins comes back veiled ---")
    reset()
    league_off()
    locations[player_id] = R0
    ok, sc = open_scene(opening="Well met, and late.")
    sc["sess"].whispering = True
    for _r in pulses(3, []):
        pass
    _hist11 = list(sc["sess"].history)
    _wi = [i for i, (_n, _t) in enumerate(_hist11) if _wh.voice_of(_t) == "whisper"]
    try:
        res = main.post_scene_join(main.SceneJoinRequest(npc_id=A))
    except Exception as exc:
        res = {"error": repr(exc)}
    _l11 = res.get("lines") or []
    check("D11a the scene stamped its whispered lines as they were said: the "
          "cast hear them, the lord only saw them said",
          bool(_wi) and all(player_id not in (_wh.heard_of(_hist11[i][1]) or {player_id})
                            and player_id in (_wh.in_room_of(_hist11[i][1]) or ())
                            and {A, B} <= set(_wh.heard_of(_hist11[i][1]) or ())
                            for i in _wi), f"{_wi}")
    check("D11b the box shows him each whisper veiled (heard, so it is drawn) "
          "and never its words",
          len(_l11) == len(_hist11) and all(
              _l11[i]["heard"] is True
              and _l11[i]["text"].startswith(_wh.LOW_VEIL)
              and str(_hist11[i][1]) not in _l11[i]["text"] for i in _wi),
          str([_l11[i] for i in _wi])[:300])
    _hs11 = _wh.heard_only(main.session_history[-len(_hist11):], player_id)
    check("D11c ...and his own transcript reads the veil, never the words",
          not any(_wh.voice_of(t) == "whisper" for _n, t in _hs11)
          and any(str(t).startswith(_wh.LOW_VEIL) for _n, t in _hs11), "")

finally:
    try:
        fake.chat.completions.create = fake._create
    except Exception:
        pass
    wait_until(lambda: not tick_engine._ambient_busy, 15)
    npc_scene.drop_job("probe over")
    npc_scene._scene = None
    ps.release_background()
    ie._paused["on"] = False
    try:
        main.fire_reckoning = _orig["reck"]
        main.generate_single_character_memory = _orig["mem"]
        main.active_parley_members = _orig["parley"]
        main.ai_client = _orig["ai"]
        _dl.shut_in = _orig_shut
        league_on()
        _oe_orig.active_order = _orig["active_order"]
    except Exception as _rx:
        print(f"[probe] restore failed: {_rx}")
    time.sleep(0.3)      # daemon threads

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
