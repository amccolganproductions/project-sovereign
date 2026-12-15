"""
THE CONDUCTOR, PHASE 4 - JOINING A CONVERSATION (plans/conductor.md), pinned.

The user, 2026-10-06: "can we add an action to join in someone else's parley,
whether an NPC-NPC or player-NPC? You could add to the prompt 'what you have
heard so far'. Because people can butt into a conversation that I am in already,
but not just because they are overhearing a conversation."

  A. A THIRD SOUL JOINS A LIVE TALK. `join_talk` at one of the people talking:
     she becomes a speaking member (never a bystander again), her `opening` is
     her first line and is spoken NEXT; rotation over three speakers never
     repeats the last speaker and gives each the tone's per-side budget (hers
     fresh from the moment she joined); a fourth joins, a fifth is refused; the
     league can no longer hand any of them an errand; a joiner's lines ride the
     bubbles under the exchange's own key.
  B. THE DOOR SHUTS, TRUTHFULLY. A date, a proposition, a flirt, a talk spoken
     low, a talk on the road, a talk nobody has spoken in yet, a soul who left it
     once, a stranger to every member at an errand or a confrontation (a stranger
     MAY join a light talk - and is paced like `talk`'s first meeting), a minor at
     a confrontation (and not at an errand): each is a brood, the scene untouched.
  C. THE LORD'S PARLEY. The target is the lord, or someone in his live parley:
     the soul is admitted through `_admit_to_parley` (the one door) and her opening
     rides the directed-line door (the knock lane) - spoken at the next turn by
     /api/parley/interject. A full circle, a talk spoken low, a council, a talk
     across a door, an hour turned private, no words to come in with: a brood.
  D. LEAVING. A member who walks off or says farewell leaves while two or more
     remain (the talk goes on, they may not come back); with two it still closes.
     A summons or the lord drawing one away does the same. Close writes every
     member's memory; the lord's Join door seats ALL of them.
  E. TALK IN THE ROOM. The idle dossier tells a soul who stands in the room and is
     not in the talk: who is talking (as HER eyes name them), what she HEARD (only
     since she came into the room; a low line is the veil; a stranger's name is the
     figure), whether it is spoken low, whether it is private - in the orchestrator's
     exact words, placed right after THE PEOPLE BESIDE YOU. Absent for a member,
     when nothing is going on, when the talk is on the road or in another room.
  F. THE MENU AND THE ENGINE. The menu line sits right after `talk`, verbatim;
     the schema lists join_talk after `talk`; INTENTS and aliases agree; the
     understudy never picks it; a decide call that names join_talk is resolved
     against the people talking.

No real LLM: a fake client. Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe join_talk_probe
"""
import datetime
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
from fastapi import HTTPException  # noqa: E402,F401
from db import conductor  # noqa: E402
from db import door_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import idle_render as ir  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import when as _when  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


ph.assert_single_identity()
conn = main.conn


def rows(q, p=None):
    return ph.rows(conn, q, p)


fort, _n = pick_fort(conn)
if not fort:
    print("SKIP: no staffed fort with plan rooms in this world.")
    sys.exit(0)
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id, p.name")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
player_id, PNAME = prow[0][0], prow[0][1]
chain = ph.fort_room_chain(conn, fort, want=2)
if not chain or len(chain) < 2:
    print("SKIP: no two connected rooms in this fort.")
    sys.exit(0)
R0, R_FAR = chain[0], chain[-1]

ph.set_clock(conn, 11 * 60)             # mid-morning, everyone awake
roster = de._load_roster(conn, fort)
cands = [m for m in roster
         if not m["is_placeholder"] and m["cid"] != player_id
         and not m.get("is_player")]
souls = []
for m in cands:
    if npc_scene._fit_to_speak(conn, m["cid"]):
        souls.append(m)
    if len(souls) == 7:
        break
if len(souls) < 7:
    print(f"SKIP: only {len(souls)} enriched souls fit to speak (need 7).")
    sys.exit(0)
S = [{"cid": m["cid"], "name": m["name"]} for m in souls]
SA, SB, SC, SD, SE, SM, SF = S
A, B, C, D, E, M, F = (s["cid"] for s in S)
ALL = [A, B, C, D, E, M, F]
NAME = {s["cid"]: s["name"] for s in S}
MEMBER = {m["cid"]: m for m in souls}
locations = main.character_locations
print(f"[probe] fort {fort}\n  rooms: {R0} / {R_FAR}\n"
      f"  souls: " + ", ".join(NAME[c] for c in ALL))

# --- the stage: grown souls who all know each other's names, one child ---------
today, _m = de.game_clock(conn)
for c in ALL:
    yrs = 10 if c == M else 30
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                 {"id": c, "d": datetime.date(today.year - yrs, 1, 1)})
_now0 = de.now_abs(conn)
for x in ALL:
    for y in ALL:
        if x != y:
            nk.ensure_knows_name(conn, x, y, "probe", _now0)

OPEN_C = "I beg your pardon, but a word on the matter of the barley."
OPEN_D = "And I would add the matter of the cellar door."
OPEN_E = "Let me in on this."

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
    "The bell rings thrice when the abbot is displeased.",
    "Then it will ring thrice tonight, for the wine is sour.",
    "Sour wine and cold cellars: a poor winter's welcome.",
    "A poor welcome, yet the fire in the hall burns bright.",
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
    """Answers each request in the right SHAPE: an idle decision (join_talk at
    `decide_target`, or brood), or a parley turn (the next distinct sentence;
    `leave_for(n)` says whether the n-th turn takes its leave)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.n_lines = 0
        self.leave_for = None
        self.decision = None
        self.texts = {}
        self.seen_user = []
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
            self.seen_user.append(msgs[1].get("content") if len(msgs) > 1
                                  else "")
            body = self.decision or {"reasoning": "probe", "intent": "brood",
                                     "target": None, "doing": "stares at the wall",
                                     "again_min": 5}
        else:
            with self.lock:
                self.n_lines += 1
                n = self.n_lines
            text = SENTENCES[(n - 1) % len(SENTENCES)]
            self.texts[n] = text
            body = {"thought": "probe", "action": "", "speech": text,
                    "stated_facts": {},
                    "leave_room": bool(self.leave_for and self.leave_for(n)),
                    "whisper": False}
        return _Resp(json.dumps(body))


fake = FakeClient()

_orig = {
    "reck": main.fire_reckoning,
    "mem": main.generate_single_character_memory,
    "parley": getattr(main, "active_parley_members", set()),
    "ai": getattr(main, "ai_client", None),
    "admit": main._admit_to_parley,
    "fill": ie._needs_fill,
}
from db import door_locks as _dl  # noqa: E402
from db import order_engine as _oe  # noqa: E402
_orig["shut"] = _dl.shut_in
_orig["active_order"] = _oe.active_order
_orig["wb"] = {k: list(v) for k, v in main.witnessed_history.items()}

MEMS = []
FILLS = []
ADMITS = []


def _admit_spy(cid, why=None):
    ADMITS.append((cid, why))
    return _orig["admit"](cid, why=why)


def _fill_spy(conn_, cid, now_min, why="", **deltas):
    FILLS.append((cid, why, dict(deltas)))
    return None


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


def reset(lord_room=None):
    wait_until(lambda: not tick_engine._ambient_busy, 15)
    npc_scene.drop_job("probe reset")
    npc_scene._scene = None
    del npc_scene._talk["lines"][:]
    del npc_scene._talk["over"][:]
    ps.release_background()
    ie._notes.clear()
    del ie._pending_decisions[:]
    ie._llm_inflight["cid"] = None
    conductor.reset()
    main.active_parley_members = set()
    main.is_whispering = False
    main.player_whispering = False
    main.door_parley.clear()
    main.bed_rolled_with.clear()
    getattr(main, "intimacy_begun_with", set()).clear()
    main.witnessed_history.clear()
    del main.session_history[:]
    door_engine._directed.clear()
    nk.unmask()
    ADMITS.clear()
    FILLS.clear()
    MEMS.clear()
    fake.leave_for = None
    fake.decision = None
    fake.seen_user.clear()
    for c in ALL:
        locations[c] = R0
    locations[player_id] = lord_room or R_FAR


def open_scene(tone="talk", opening="Well met, and late.", a=SA, b=SB):
    ok = npc_scene.open_scene(conn, fort, a, b, R0, de.now_abs(conn),
                              opening=opening, reason="probe", tone=tone,
                              locations=locations)
    sc_ = npc_scene.live()
    if sc_ is not None:
        sc_["labels"] = {}               # a known cast: nothing varies
        sc_["sess"].label_maps = {}
    return ok, sc_


def adv():
    return npc_scene.advance(conn, fort, locations, roster, player_id, [],
                             fake, de.now_abs(conn))


def ctx_of(cid, strangers=()):
    """The minimal context `_execute` needs - the people beside her, strangers
    flagged as the snapshot would."""
    return {"cid": cid, "name": NAME[cid], "room": locations.get(cid),
            "co_present": [{"cid": o, "name": NAME[o], "shown": NAME[o],
                            "stranger": o in strangers, "tags": [],
                            "memory": None}
                           for o in ALL if o != cid],
            "arc": None, "grudge": None, "flame": None,
            "player_grudge": False}


def decision_to(target_cid, opening=OPEN_C, name=None):
    tgt = ({"is_player": True, "name": name or PNAME}
           if target_cid == player_id
           else {"cid": target_cid, "name": NAME[target_cid]})
    return {"intent": "join_talk", "target": tgt, "opening": opening,
            "doing": "steps into the talk", "again_min": 30}


def join(cid, target_cid, opening=OPEN_C, strangers=()):
    return ie._execute(conn, fort, ctx_of(cid, strangers),
                       decision_to(target_cid, opening), locations,
                       player_id, [])


def snapshot(cid):
    return ie._snapshot_context(conn, fort, MEMBER[cid], roster, locations,
                                player_id, de.now_abs(conn))


try:
    main.fire_reckoning = lambda **kw: None
    main.generate_single_character_memory = lambda *a, **kw: MEMS.append(a[0])
    main._admit_to_parley = _admit_spy
    ie._needs_fill = _fill_spy
    _dl.shut_in = lambda *a, **kw: False          # the door law is not on trial
    _oe.active_order = lambda *a, **k: None
    main.ai_client = fake

    # =======================================================================
    # A. A THIRD SOUL JOINS A LIVE TALK
    # =======================================================================
    print("\n--- A. a third soul joins a live talk ---")
    reset()
    ok, sc = open_scene()
    check("A0 the stage: a toned talk of two is open, the lord elsewhere",
          ok and sc is not None and sc["max_turns"] == 4
          and npc_scene.member_cids(sc) == [A, B])
    v = adv()
    check("A1 the mover's opening is spoken (one line, A's)",
          v == "scene:line" and sc["lines"] == ["Well met, and late."]
          and sc["line_by"] == [A], f"{v} {sc['lines']}")
    check("A2 C stood in the room for it: her ears are on the line (the record "
          "TALK IN THE ROOM reads)",
          sc["line_ears"] and C in sc["line_ears"][0], str(sc["line_ears"]))
    res = join(C, A)
    check("A3 join_talk at one of the people talking seats her in the scene",
          res == "join_talk:scene" and npc_scene.member_cids(sc) == [A, B, C],
          f"{res} {npc_scene.member_cids(sc)}")
    check("A3b (bf1107 C-TRANSCRIPT-2) the line she came in at is filed, so a "
          "whisper said before it is never hers on /api/scene/join",
          sc.get("joined_at", {}).get(C) == len(sc["sess"].history),
          f"{sc.get('joined_at')} {len(sc['sess'].history)}")
    # bug 20261120-223122 (Neon on e8a14197: the scene's own history carried
    # heard=None, so a joiner's prompt read an earlier whisper word for word).
    # The scene stamps each line as it is said; a joiner who stood by sees a
    # whisper veiled with its deeds, one who was not there sees nothing.
    from types import SimpleNamespace as _NS
    _sc2 = {"a": {"cid": A, "name": NAME[A]}, "b": {"cid": B, "name": NAME[B]},
            "joiners": [], "bystanders": [{"cid": C, "name": NAME[C]}],
            "hist_heard": [], "sess": _NS(history=_when.Transcript(), members={A, B})}
    _sc2["sess"].history.append((NAME[A], "Aloud, for the room."))
    _g2 = _when.said("Low words, for him.", _when.current_abs(), voice="whisper")
    _g2.deeds = (f"*{NAME[A]} hands 2 silver to {NAME[B]}.*",)
    _sc2["sess"].history.append((NAME[A], _g2))
    npc_scene._top_up_hist(_sc2, False, player_id)
    _v2 = [str(t) for _n, t in _when.heard_only(_sc2["sess"].history, C, NAME[C])]
    check("A3c a soul who stood by hears the spoken line and sees the whisper "
          "veiled with its coin, never its words",
          _v2 == ["Aloud, for the room.",
                  f"{npc_scene.LOW_VEIL} *{NAME[A]} hands 2 silver to {NAME[B]}.*"],
          str(_v2))
    check("A3d ...the cast read it whole, one not there reads nothing of it, "
          "and the history's length and flags are untouched",
          [str(t) for _n, t in _when.heard_only(_sc2["sess"].history, B)]
          == ["Aloud, for the room.", "Low words, for him."]
          and _when.heard_only(_sc2["sess"].history, "nobody-here") == []
          and len(_sc2["sess"].history) == 2 and _sc2["hist_heard"] == [False, False],
          str(_sc2["hist_heard"]))
    check("A4 she is in the slot's own membership: busy, and the league's "
          "`_parley_members` holds her",
          C in sc["sess"].members and C in ps.busy_cids()
          and C in ie._parley_members())
    check("A5 her budget is the tone's, fresh: 0 lines spoken, owed the floor, "
          "her opening queued",
          sc["turns"][C] == 0 and sc["join_next"] == [C]
          and sc["join_openings"] == {C: OPEN_C})
    check("A6 stepping in is worth company: social +10, credited once",
          [f for f in FILLS if f[0] == C] == [
              (C, "stepped into a talk", {"social": 10})], str(FILLS))
    n_before = fake.n_lines
    v = adv()
    check("A7 her opening is spoken NEXT, mechanically - no model call",
          v == "scene:line" and sc["lines"][-1] == OPEN_C
          and sc["line_by"][-1] == C and fake.n_lines == n_before,
          f"{v} {sc['lines']}")
    check("A8 ...and it counts as her first of the talk's lines; nothing owed",
          sc["turns"][C] == 1 and sc["join_next"] == []
          and C not in sc["join_openings"])
    check("A9 what she heard from the room's edge is hers: the record of what "
          "she heard of the talk holds the opening line she stood in the room "
          "for",
          any(t == "Well met, and late." for _n, t in sc["sess"].witnessed[C]),
          str(sc["sess"].witnessed.get(C)))
    # run the talk out
    guard = 0
    while npc_scene.live() is sc and guard < 60:
        adv()
        guard += 1
    by = list(sc["line_by"])
    check("A10 rotation over three speakers never repeats the last speaker "
          "while another has lines left",
          len(by) >= 9 and all(x != y for x, y in zip(by, by[1:])), str(by))
    check("A11 each of the three had exactly the per-side budget (4) - the "
          "joiner's counted from the moment she joined",
          sorted((c, by.count(c)) for c in (A, B, C))
          == sorted([(A, 4), (B, 4), (C, 4)]) and len(by) == 12, str(by))
    check("A12 the talk closed when all three were spent, the slot released",
          npc_scene.live() is None and ps.background_parley() is None)
    wait_until(lambda: len(MEMS) >= 3, 5)
    check("A13 closing wrote EVERY member's memory (all three souls) and set "
          "their cooldowns",
          set(MEMS) == {A, B, C}
          and all((ie._notes.get(c) or {}).get("next_after", 0) > 0
                  for c in (A, B, C)), str(MEMS))

    # --- a fourth joins, a fifth is refused -----------------------------------
    reset()
    ok, sc = open_scene()
    adv()
    r_c = join(C, A, OPEN_C)
    adv()
    r_d = join(D, B, OPEN_D)
    r_e = join(E, A, OPEN_E)
    check("A14 a fourth joins (four speaking), a fifth is refused - a brood, "
          "the cast unchanged",
          r_c == "join_talk:scene" and r_d == "join_talk:scene"
          and r_e == "brood" and npc_scene.member_cids(sc) == [A, B, C, D]
          and E not in sc["sess"].members
          and npc_scene.MAX_SCENE_SPEAKERS == 4,
          f"{r_c} {r_d} {r_e} {npc_scene.member_cids(sc)}")
    from db import decisions as _dec_jt
    _led_e = _dec_jt.recent(conn, E, limit=20, days=30)
    check("A15 ...and the refusal is recorded truthfully in the ledger: what she meant and "
          "that it did not come to pass, never 'joined'",
          any("joined talk" in x and "did not come to pass" in x for x in _led_e),
          str(_led_e[:2]))
    # the order of the next speakers with 4 in the cast: joiners owed, then rotation
    seq_before = len(sc["lines"])
    guard = 0
    while npc_scene.live() is sc and guard < 80:
        adv()
        guard += 1
    by4 = list(sc["line_by"])
    check("A16 four speakers: each spoke exactly 4 lines, never the same soul "
          "twice running while another had lines left",
          all(by4.count(c) == 4 for c in (A, B, C, D))
          and all(x != y for x, y in zip(by4, by4[1:])), str(by4))

    # --- the bubbles: a joiner's line hangs over her, under the exchange's key
    reset(lord_room=R0)
    ok, sc = open_scene()
    adv()
    join(C, A, OPEN_C)
    del npc_scene._talk["lines"][:]
    adv()
    pop = npc_scene.pop_scene_talk(player_id, locations)
    check("A17 the lord hears a joiner's first line as a bubble over HER, "
          "under the key the pair opened with",
          pop is not None and pop["key"] == f"{A}|{B}"
          and pop["lines"] and pop["lines"][-1]["cid"] == C
          and pop["lines"][-1]["text"] == OPEN_C and pop["joinable"] is True,
          str(pop))
    ex = npc_scene.room_exchange(R0, conn=conn, player_id=player_id)
    check("A18 the room's ear carries the whole cast and who said each line",
          ex and [m["cid"] for m in ex["members"]] == [A, B, C]
          and ex["by_cid"][-1] == C, str(ex and ex.get("members")))

    # --- the lord's Join door seats ALL of them -------------------------------
    clock_j = de.now_abs(conn)
    try:
        res_j = main.post_scene_join(main.SceneJoinRequest(npc_id=C))
    except Exception as exc:
        res_j = {"error": repr(exc)}
    check("A19 the lord's Join door takes every speaker into his parley (three, "
          "not the first two)",
          res_j.get("joined") is True
          and main.active_parley_members == {player_id, A, B, C}
          and {m["cid"] for m in res_j.get("members", [])} == {A, B, C}
          and npc_scene.live() is None, str(res_j)[:300])

    # --- a table that talks on is ALL of them (the handoff) -------------------
    reset()
    ok_h = npc_scene.handoff_parley_to_npc_scene(
        conn, fort, [A, B, C], R0, de.now_abs(conn),
        [(NAME[A], "Hail."), (NAME[B], "Well met.")])
    sc_h = npc_scene.live()
    check("A20 a table of three the lord left talks on as three speakers",
          ok_h and npc_scene.member_cids(sc_h) == [A, B, C], str(ok_h))
    guard = 0
    while npc_scene.live() is sc_h and guard < 60:
        adv()
        guard += 1
    check("A21 ...each of them spoke, and it ended when all were spent (the "
          "old handoff scene could never reach 'spent' for its third soul)",
          {A, B, C} <= set(sc_h["line_by"]) and npc_scene.live() is None
          and guard < 60, f"{set(sc_h['line_by'])} guard={guard}")

    # --- the PIPELINE: a join between a line's prepare and its commit ---------
    reset()
    ok, sc_p = open_scene()
    adv()                                      # the opening
    v_p, job_p = npc_scene.advance_prepare(conn, fort, locations, roster,
                                           player_id, [], fake,
                                           de.now_abs(conn))
    check("A22 the stage: a line is prepared and waits on the pipeline",
          v_p is None and job_p is not None
          and npc_scene.pending_job() is job_p, str(v_p))
    r_pj = join(C, A, OPEN_C)
    job_p.run()
    v_pc = npc_scene.advance_commit(job_p, locations, roster,
                                    de.now_abs(conn))
    check("A23 a soul who joins while a line is in flight does not spoil it: "
          "the line lands, she is still seated, and she speaks next",
          r_pj == "join_talk:scene" and v_pc == "scene:line"
          and C in npc_scene.member_cids(sc_p)
          and sc_p["join_next"] == [C], f"{r_pj} {v_pc}")
    adv()
    check("A24 ...with her own words",
          sc_p["lines"][-1] == OPEN_C and sc_p["line_by"][-1] == C)

    # =======================================================================
    # B. THE DOOR SHUTS, TRUTHFULLY
    # =======================================================================
    print("\n--- B. refusals: each is a brood, the scene untouched ---")

    def refused(label, setup=None, joiner=C, target=A, strangers=(),
                tone="talk", lines=True, expect_in=False, opening=OPEN_C):
        reset()
        ok_, sc_ = open_scene(tone=tone)
        if lines:
            adv()
        if setup:
            setup(sc_)
        before = list(npc_scene.member_cids(sc_))
        r_ = join(joiner, target, opening, strangers=strangers)
        stayed = npc_scene.member_cids(sc_) == before
        if expect_in:
            check(label, r_ == "join_talk:scene" and joiner in
                  npc_scene.member_cids(sc_), f"{r_}")
        else:
            check(label, r_ == "brood" and stayed
                  and joiner not in sc_["sess"].members
                  and not sc_.get("join_next"), f"{r_} {stayed}")
        return sc_

    def _mk_date(s):
        s["date"] = {"n": 1, "directives": {}, "arc_id": "probe"}

    def _mk_prop(s):
        s["tone"] = "proposition"

    def _mk_flirt(s):
        s["tone"] = "flirt"

    def _mk_low(s):
        s["sess"].whispering = True

    def _mk_lowline(s):
        s["line_low"][-1] = True

    def _mk_walk(s):
        s["walk"] = {"leader": A, "follower": B, "to": R_FAR, "name": "x"}

    def _mk_left(s):
        s["left"] = [C]

    refused("B1 a courtship date is private: refused", _mk_date)
    refused("B2 a proposition is private: refused", _mk_prop)
    refused("B3 a flirt is private: refused", _mk_flirt)
    check("B3b the romantic tones are exactly the private ones the door knows",
          {"proposition", "flirt"} <= set(npc_scene.ROMANTIC_TONES))
    refused("B4 a talk spoken LOW (the speaker's voice) is refused", _mk_low)
    refused("B5 a talk whose last said line was filed low is refused",
            _mk_lowline)
    refused("B6 a talk on the road (a walk under way) is refused", _mk_walk)
    refused("B7 a talk nobody has spoken in yet is refused (the mover's own "
            "first words come first)", lines=False)
    refused("B8 a soul who left this talk once may not come back", _mk_left)
    # a stranger to every member
    refused("B9 a stranger to every member may NOT join an errand",
            tone="errand", strangers=(A, B),
            setup=lambda s: [nk.mask_identity(C, A), nk.mask_identity(C, B)])
    refused("B10 ...nor a confrontation", tone="confront", strangers=(A, B),
            setup=lambda s: [nk.mask_identity(C, A), nk.mask_identity(C, B)])
    reset()
    ok_, sc_s = open_scene(tone="talk")
    adv()
    nk.mask_identity(C, A)
    nk.mask_identity(C, B)
    r_s = join(C, A, OPEN_C, strangers=(A, B))
    check("B11 ...but a stranger MAY step into a light talk - a first meeting "
          "for her, paced like talk's",
          r_s == "join_talk:scene" and C in npc_scene.member_cids(sc_s)
          and ie._notes[C].get("stranger_talk_min") == de.now_abs(conn),
          f"{r_s} {ie._notes.get(C)}")
    reset()
    ok_, sc_s2 = open_scene(tone="meet")
    adv()
    nk.mask_identity(C, A)
    nk.mask_identity(C, B)
    check("B12 ...and a first meeting (meet)",
          join(C, A, OPEN_C, strangers=(A, B)) == "join_talk:scene")
    reset()
    ok_, sc_s3 = open_scene(tone="talk")
    adv()
    nk.mask_identity(C, A)
    nk.mask_identity(C, B)
    ie._note(C)["stranger_talk_min"] = de.now_abs(conn) - 10
    r_p = join(C, A, OPEN_C, strangers=(A, B))
    check("B13 ...but not a second new face within the half-day: brood",
          r_p == "brood" and C not in npc_scene.member_cids(sc_s3), str(r_p))
    # she knows one of them: not a stranger to EVERY member, errands are open
    refused("B14 a soul who knows even one of them may join an errand",
            tone="errand", expect_in=True)
    # minors
    refused("B15 a minor may not join a confrontation", tone="confront",
            joiner=M)
    refused("B16 ...but may join an errand", tone="errand", joiner=M,
            expect_in=True)
    refused("B17 ...and a light talk", tone="talk", joiner=M, expect_in=True)
    # nothing to join
    reset()
    r_n = join(C, A)
    check("B18 no live talk with that person: brood (and the memory is the "
          "truthful one)", r_n == "brood" and npc_scene.live() is None)
    reset()
    ok_, sc_x = open_scene()
    adv()
    locations[D] = R_FAR
    r_x = join(C, D)
    check("B19 a target who is not one of those talking (and elsewhere): brood",
          r_x == "brood" and npc_scene.member_cids(sc_x) == [A, B])
    reset()
    ok_, sc_x = open_scene()
    adv()
    locations[C] = R_FAR
    r_x = join(C, A)
    check("B20 a soul not in the talk's room cannot step into it: brood",
          r_x == "brood" and C not in npc_scene.member_cids(sc_x))
    reset()
    ok_, sc_x = open_scene()
    adv()
    r_x = join(C, A, opening=None)
    check("B21 a join with no words of her own is a join all the same - her "
          "first line is generated at her turn, not mechanical",
          r_x == "join_talk:scene" and sc_x["join_next"] == [C]
          and not sc_x["join_openings"])
    n_b = fake.n_lines
    adv()
    check("B22 ...the model speaks it (a call was made), she holds the floor "
          "first, and her turn is spent",
          fake.n_lines == n_b + 1 and sc_x["line_by"][-1] == C
          and sc_x["turns"][C] == 1 and sc_x["join_next"] == [])

    # =======================================================================
    # C. THE LORD'S PARLEY
    # =======================================================================
    print("\n--- C. joining the lord's own parley ---")

    def lord_parley(extra=()):
        reset(lord_room=R0)
        main.active_parley_members = {player_id, A, *extra}
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
        del main.session_history[:]
        main.session_history.append((PNAME, "Good day to you, steward."))

    lord_parley()
    r_l = join(C, A, OPEN_C)
    check("C1 join_talk at someone in the lord's parley goes through "
          "_admit_to_parley (the one door) and the soul is a member",
          r_l == "join_talk:parley" and C in main.active_parley_members
          and any(cid == C for cid, _w in ADMITS), f"{r_l} {ADMITS}")
    q = [d for d in door_engine._directed if d["join"] == C]
    # PLAN_opener N2 (11-30): no written line rides the door - her entrance is a turn
    check("C2 her entrance is queued on the directed-line door, as the knock "
          "lane does: a generated turn, her room, kind 'knock'",
          len(q) == 1 and not q[0]["line"] and q[0]["generate"] is True
          and q[0]["kind"] == "knock"
          and q[0]["room"] == R0 and q[0]["hostile"] is False
          and q[0]["overheard"] is True,
          str(list(door_engine._directed)))
    check("C3 the entry reason is the knock lane's own words",
          main.parley_entry_reason.get(C) == "you came to him with a word",
          str(main.parley_entry_reason))
    check("C4 the pulse would advertise it (a directed line waits for his "
          "parley's interject)", door_engine.directed_waiting())
    check("C5 stepping in is worth company: social +10",
          (C, "stepped into a talk", {"social": 10}) in FILLS, str(FILLS))
    ADMITS.clear()
    res_i = main.post_parley_interject()
    turn = (res_i or {}).get("turn") or {}
    # 2026-10-09 (user): a soul who joins a talk she OVERHEARD carries it on;
    # her decide-time opening (written without the transcript) is not recited.
    check("C6 at the next turn /api/parley/interject she speaks - a generated "
          "turn that takes the talk up (she was in the room: overheard), never "
          "her pre-baked opening",
          (res_i or {}).get("spoke") is True and turn.get("winner_id") == C
          and turn.get("speech") != OPEN_C
          and (NAME[C], OPEN_C) not in [(n_, str(t_)) for n_, t_ in
                                        main.session_history], str(res_i)[:300])
    check("C7 ...entering through the one door again (idempotent), still a "
          "member", any(cid == C for cid, _w in ADMITS)
          and C in main.active_parley_members)
    # the lord as target
    lord_parley()
    r_l2 = join(C, player_id, OPEN_C)
    check("C8 the lord himself as target: joined",
          r_l2 == "join_talk:parley" and C in main.active_parley_members,
          str(r_l2))

    def lord_refused(label, setup, opening=OPEN_C):
        lord_parley()
        setup()
        before = set(main.active_parley_members)
        r_ = join(C, A, opening)
        check(label, r_ == "brood" and main.active_parley_members == before
              and not list(door_engine._directed)
              and not any(cid == C for cid, _w in ADMITS), f"{r_}")

    lord_refused("C9 a full circle refuses her",
                 lambda: setattr(main, "active_parley_members",
                                 {player_id, A, *[f"probe_fill_{i}"
                                                  for i in range(8)]}))
    lord_refused("C10 a talk spoken low (the NPC's voice) refuses her",
                 lambda: setattr(main, "is_whispering", True))
    lord_refused("C11 ...or the lord's own whisper",
                 lambda: setattr(main, "player_whispering", True))
    lord_refused("C12 a talk across a door refuses her",
                 lambda: main.door_parley.update({"cid": A, "room": R_FAR,
                                                  "player": player_id}))
    lord_refused("C13 an hour that has turned private (a bed rolled) refuses "
                 "her", lambda: main.bed_rolled_with.add(A))
    # PLAN_opener N2 (11-30): words are no longer required - her entrance is her own
    # turn - so a soul whose decision wrote none comes in like any other.
    lord_parley()
    check("C14 a soul whose decision wrote no words still steps in (her turn is hers)",
          join(C, A, None) == "join_talk:parley" and C in main.active_parley_members)
    # a council: the lord at the board
    lord_parley()
    _orig_formal = ps.formal_live
    ps.formal_live = lambda: True
    try:
        r_f = join(C, A, OPEN_C)
        ok_f = (r_f == "brood" and C not in main.active_parley_members)
    finally:
        ps.formal_live = _orig_formal
    check("C15 a council's closed sitting refuses her", ok_f, str(r_f))
    # the lord not in a parley / in another room
    reset(lord_room=R0)
    r_none = join(C, player_id, OPEN_C)
    check("C16 the lord in no parley: nothing to join, brood",
          r_none == "brood" and not list(door_engine._directed))
    lord_parley()
    locations[player_id] = R_FAR
    r_far = join(C, A, OPEN_C)
    check("C17 the lord's parley is in another room: brood",
          r_far == "brood" and C not in main.active_parley_members)
    locations[player_id] = R0
    main.active_parley_members = {player_id}
    r_solo = join(C, player_id, OPEN_C)
    check("C18 the lord alone (no soul in his talk): nothing to join",
          r_solo == "brood")
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    main.active_parley_members = set()

    # =======================================================================
    # D. LEAVING
    # =======================================================================
    print("\n--- D. leaving a talk of three ---")
    reset()
    ok, sc = open_scene()
    adv()
    join(C, A)
    adv()                                     # her opening
    adv()                                     # a generated line: it counts
    left_ok = npc_scene.leave(conn, C, "probe")
    check("D1 one speaker leaves a talk of three: it goes on with two, they "
          "are on the record as having left, free of the slot",
          left_ok is True and npc_scene.member_cids(sc) == [A, B]
          and sc["left"] == [C] and C not in sc["sess"].members
          and C not in ps.busy_cids() and npc_scene.live() is sc)
    wait_until(lambda: C in MEMS, 5)
    check("D2 ...and her memory of the talk is written now, not left for the "
          "close", C in MEMS and (ie._notes.get(C) or {}).get("next_after", 0)
          > 0, str(MEMS))
    check("D3 ...she may not come back (the door says she left)",
          npc_scene.can_join(conn, sc, C, locations)[0] == "left"
          and join(C, A) == "brood")
    check("D4 with two left, leave() does nothing - a farewell closes the "
          "talk as it always did",
          npc_scene.leave(conn, B, "probe") is False
          and npc_scene.live() is sc)
    # a farewell by one of three
    reset()
    ok, sc = open_scene()
    adv()
    join(C, A)
    adv()
    n0 = fake.n_lines
    fake.leave_for = lambda n: n == n0 + 1    # the next generated turn leaves
    v = adv()
    gone_c = [c for c in (A, B, C) if c in (sc.get("left") or [])]
    check("D5 a farewell in a talk of three is the speaker's: they leave, "
          "the talk goes on with two",
          v == "scene:left" and len(gone_c) == 1 and npc_scene.live() is sc
          and len(npc_scene.member_cids(sc)) == 2, f"{v} {sc.get('left')}")
    fake.leave_for = lambda n: n == n0 + 2
    v2 = adv()
    check("D6 ...and a farewell in the talk of two closes it, as always",
          v2 == "scene:closed" and npc_scene.live() is None, str(v2))
    # a member who walks off
    reset()
    ok, sc = open_scene()
    adv()
    join(C, A)
    adv()
    join(D, B)
    adv()
    locations[D] = R_FAR
    adv()
    check("D7 a member who walks away from a talk of four leaves it (three "
          "remain), the others undisturbed",
          npc_scene.live() is sc and D not in npc_scene.member_cids(sc)
          and D in sc["left"] and len(npc_scene.member_cids(sc)) == 3,
          f"{npc_scene.member_cids(sc)} {sc.get('left')}")
    # the lord draws one of three away
    reset()
    ok, sc = open_scene()
    adv()
    join(C, A)
    adv()
    main.active_parley_members = {player_id, C}
    adv()
    check("D8 the lord drawing one of three into his parley takes only them "
          "out of the talk",
          npc_scene.live() is sc and C not in npc_scene.member_cids(sc)
          and C in sc["left"], f"{npc_scene.member_cids(sc)}")
    # a soul gone from the cast (dead, un-materialised) mid-talk of three
    reset()
    ok, sc = open_scene()
    adv()
    join(C, A)
    adv()
    _orig_fetch = main.fetch_characters

    def _fetch_without_c(conn_, *a, **kw):
        player_, chars_ = _orig_fetch(conn_, *a, **kw)
        return player_, [c_ for c_ in chars_ if c_["id"] != C]

    main.fetch_characters = _fetch_without_c
    try:
        v_lost = adv()
        ok_lost = (v_lost == "scene:lost-member" and npc_scene.live() is sc
                   and C not in npc_scene.member_cids(sc) and C in sc["left"])
        v_lost2 = adv()                       # the two left talk on
        v_lost3 = None
        sc["turns"][A] = 0
        locations[B] = R_FAR
        v_lost3 = adv()                       # ...and a pair parted closes
    finally:
        main.fetch_characters = _orig_fetch
    check("D8b a soul gone from the cast of three is struck from it and the "
          "other two talk on (a pair that has lost one closes, as before)",
          ok_lost and v_lost2 in ("scene:line", "scene:left")
          and v_lost3 == "scene:parted" and npc_scene.live() is None,
          f"{v_lost} {v_lost2} {v_lost3}")
    locations[B] = R0
    # a summons (the errand engine's door)
    reset()
    ok, sc = open_scene()
    adv()
    join(C, A)
    adv()
    from db import send_out as _so  # noqa: E402
    check("D9 sending-out holds every member of the live talk (a joiner is "
          "not sent out mid-sentence), and the league's veto list does too",
          {A, B, C} <= set(_so._held_cids())
          and {A, B, C} <= set(ie._parley_members()))
    check("D10 the forced lane's and the vampire's pickers see the whole "
          "cast as busy (member_cids is the one list)",
          set(npc_scene.member_cids()) == {A, B, C})

    # =======================================================================
    # E. TALK IN THE ROOM
    # =======================================================================
    print("\n--- E. the idle dossier: TALK IN THE ROOM ---")
    reset()
    locations[C] = R_FAR                       # she is NOT in the room yet
    ok, sc = open_scene()
    sc["max_turns"] = 15                       # a long talk: it must outlast this
    adv()
    adv()                                      # two lines said without her
    locations[C] = R0                          # she walks in
    adv()
    adv()
    adv()                                      # three more, with her there
    lines_all = list(sc["lines"])
    t = npc_scene.overheard_by(conn, sc, C)
    heard_texts = [ln["text"] for ln in (t or {}).get("lines", [])]
    check("E1 a soul who walked in half-way hears only what was said since: "
          "the three lines after her arrival, not the two before",
          t is not None and heard_texts == lines_all[2:5],
          f"{heard_texts} vs {lines_all}")
    check("E2 ...the names are the cast, as her eyes name them, and it is "
          "neither low nor private",
          t["names"] == [NAME[A], NAME[B]] and t["kind"] == "scene"
          and t["low"] is False and t["private"] is False, str(t))
    check("E3 ...a member, one who left, and a talk on the road hear nothing "
          "of it as an onlooker",
          npc_scene.overheard_by(conn, sc, A) is None
          and npc_scene.overheard_by(conn, dict(sc, left=[C]), C) is None
          and npc_scene.overheard_by(conn, dict(sc, walk={"x": 1}), C) is None)
    # a longer talk: only the last four
    for _i in range(4):
        adv()
    t4 = npc_scene.overheard_by(conn, sc, C)
    check("E4 only the last four lines she heard are told",
          len(t4["lines"]) == 4
          and [ln["text"] for ln in t4["lines"]] == sc["lines"][-4:],
          str(t4["lines"]))
    # low line -> the veil; low talk -> low
    k = len(sc["lines"]) - 1
    sc["line_low"][k] = True
    t_l = npc_scene.overheard_by(conn, sc, C)
    check("E5 a line spoken low reaches her as the veil, never the words",
          t_l["lines"][-1]["text"] == npc_scene.LOW_VEIL
          and sc["lines"][k] not in json.dumps(t_l), str(t_l["lines"][-1]))
    sc["line_low"][k] = False
    sc["sess"].whispering = True
    check("E6 a talk spoken low is flagged low",
          npc_scene.overheard_by(conn, sc, C)["low"] is True)
    sc["sess"].whispering = False
    sc["tone"] = "flirt"
    check("E7 a flirt, a proposition and a date are flagged private",
          npc_scene.overheard_by(conn, sc, C)["private"] is True)
    sc["tone"] = "proposition"
    check("E7b ...", npc_scene.overheard_by(conn, sc, C)["private"] is True)
    sc["tone"] = "talk"
    sc["date"] = {"n": 1}
    check("E7c ...", npc_scene.overheard_by(conn, sc, C)["private"] is True)
    sc["date"] = None
    # a stranger: described figure, true name never
    nk.mask_identity(C, A)
    sc["lines"][-1] = f"{NAME[A]}, hear me out."
    sc["line_by"][-1] = B
    t_m = npc_scene.overheard_by(conn, sc, C)
    t_m_said = {k: v for k, v in t_m.items() if k != "people"}  # what is TOLD
    check("E8 a speaker she cannot name is the figure she sees - in the names, "
          "on the lines and inside the words; the true name reaches her "
          "nowhere",
          NAME[A] not in json.dumps(t_m_said) and t_m["names"][0] != NAME[A]
          and t_m["names"][1] == NAME[B], str(t_m_said)[:600])
    nk.unmask()
    check("E8b ...(a described figure after the first name is lowered in the "
          "run of names)",
          npc_scene.label_list([{"label": "Ysolde", "known": True},
                                {"label": "A groom", "known": False}])
          == ["Ysolde", "a groom"])

    # the snapshot + the renderer
    sc["lines"][-1] = SENTENCES[0]
    sc["line_by"][-1] = A
    ctx_c = snapshot(C)
    tr = ctx_c.get("talk_in_room")
    check("E9 the snapshot carries it: one scene talk for the bystander, "
          "with its people for the resolver",
          isinstance(tr, list) and len(tr) == 1 and tr[0]["kind"] == "scene"
          and "talk_people" in ctx_c, str(tr)[:300])
    json.dumps({k: ctx_c[k] for k in ("talk_in_room", "talk_people")})
    msg = ir.render(ctx_c, licence_text=ie.IDLE_ADULT_LICENCE)
    head = "TALK IN THE ROOM"
    i_head = msg.find("\n" + head + "\n") + 1
    i_beside = msg.find("THE PEOPLE BESIDE YOU")
    i_next = min(x for x in (msg.find("\nELSEWHERE WITHIN REACH\n"),
                             msg.find("\nYOUR SCHEME\n")) if x >= 0)
    check("E10 rendered under its heading, right after THE PEOPLE BESIDE YOU",
          0 < i_beside < i_head < i_next, f"{i_beside} {i_head} {i_next}")
    body = msg[i_head:i_next].strip()
    exp_lines = [f"{head}",
                 f"{NAME[A]} and {NAME[B]} are talking.",
                 "What you have heard so far:"]
    exp_lines += [f"- {NAME[sc['line_by'][i]]}: {sc['lines'][i]}"
                  for i in range(len(sc["lines"]) - 4, len(sc["lines"]))]
    check("E11 ...in the orchestrator's exact words - the first line, the "
          "heard-so-far line, each line as '- name: words'",
          body.split("\n") == exp_lines, f"\n{body}\n!=\n" + "\n".join(exp_lines))
    check("E12 ...no private line, no low line when neither applies",
          "private talk" not in body and "too low" not in body)
    # the pure renderer's variants
    base = {"talk_in_room": [{"kind": "scene", "names": ["Ysolde", "a groom"],
                              "low": True, "private": True, "lines": [
                                  {"who": "Ysolde", "text": "hush"}]}]}
    out_low = "\n".join(ir._talk(base))
    check("E13 spoken low: the low-voice line replaces the heard lines "
          "(nothing is told of the words), and a private talk says so",
          out_low.split("\n") == [
              "Ysolde and a groom are talking.",
              "They speak too low for you to catch a word.",
              "It is a private talk; it is not yours to join."], out_low)
    lordv = {"talk_in_room": [{"kind": "lord", "names": ["Ysolde"],
                               "low": False, "private": False, "lines": [
                                   {"who": "the lord", "text": "Speak."},
                                   {"who": "Ysolde", "text": "My lord."}]}]}
    out_lord = "\n".join(ir._talk(lordv))
    check("E14 the lord's parley: 'The lord is in talk with ...'",
          out_lord.split("\n") == [
              "The lord is in talk with Ysolde.",
              "What you have heard so far:",
              "- the lord: Speak.", "- Ysolde: My lord."], out_lord)
    check("E15 two conversations are two blocks; none, no section",
          len(ir._talk({"talk_in_room": base["talk_in_room"]
                        + lordv["talk_in_room"]})) == 2
          and ir._talk({}) == [] and ir._talk({"talk_in_room": []}) == []
          and "TALK IN THE ROOM" not in ir.render({"clock": {}}))
    # absent for a member / no talk / another room
    ctx_a = snapshot(A)
    check("E16 absent for a soul in the talk herself",
          ctx_a["talk_in_room"] == []
          and "TALK IN THE ROOM" not in ir.render(ctx_a))
    locations[C] = R_FAR
    ctx_far = snapshot(C)
    locations[C] = R0
    check("E17 absent when the talk is in another room",
          ctx_far["talk_in_room"] == [])
    npc_scene._scene = None
    ps.release_background()
    ctx_none = snapshot(C)
    check("E18 absent when nothing is going on",
          ctx_none["talk_in_room"] == []
          and "TALK IN THE ROOM" not in ir.render(ctx_none))

    # the lord's parley, as a dossier
    reset(lord_room=R0)
    main.active_parley_members = {player_id, A}
    main.witnessed_history.setdefault(C, [])
    wb = main.witnessed_history[C]
    wb.append((PNAME, "Good day to you, steward."))
    wb.append((NAME[A], "A fair day, my lord, if cold."))
    wb.append((NAME[A], _when.said("A thing for your ear alone.",
                                   _when.current_abs(), voice="whisper")))
    wb.append((NAME[A], "*bows low*"))
    wb.append(("Somebody Unknown", "I should not be heard of."))
    tl = _lord = ie._lord_talk_overheard(conn, C, R0, locations, player_id)
    check("E19 the lord's parley is told too: who is with him, as her eyes "
          "name them, and what she heard of it - his words as 'the lord', a "
          "low line as the veil, narration and unknown voices left out",
          tl is not None and tl["kind"] == "lord"
          and tl["names"] == [NAME[A]] and tl["low"] is False
          and tl["lines"] == [
              {"who": "the lord", "text": "Good day to you, steward."},
              {"who": NAME[A], "text": "A fair day, my lord, if cold."},
              {"who": NAME[A], "text": npc_scene.LOW_VEIL}], str(tl))
    ctx_l = snapshot(C)
    check("E20 ...in the snapshot, and absent for a member of his parley",
          [t_["kind"] for t_ in ctx_l["talk_in_room"]] == ["lord"]
          and snapshot(A)["talk_in_room"] == [])
    main.is_whispering = True
    check("E21 a parley spoken low is flagged low",
          ie._lord_talk_overheard(conn, C, R0, locations, player_id)
          ["low"] is True)
    main.is_whispering = False
    main.bed_rolled_with.add(A)
    check("E22 an hour turned private is flagged private",
          ie._lord_talk_overheard(conn, C, R0, locations, player_id)
          ["private"] is True)
    main.bed_rolled_with.clear()
    main.active_parley_members = {player_id}
    check("E23 the lord alone tells nothing",
          ie._lord_talk_overheard(conn, C, R0, locations, player_id) is None)
    # an EARLIER conversation she stood in the room for is not this one
    main.active_parley_members = {player_id, A}
    main.witnessed_history.clear()
    _t_now = de.now_abs(conn)
    wb2 = main.witnessed_history.setdefault(C, [])
    wb2.append((PNAME, _when.said("An hour's old talk, long over.",
                                  _t_now - 300)))
    wb2.append((NAME[A], _when.said("Its answer.", _t_now - 299)))
    wb2.append((PNAME, _when.said("The new talk begins.", _t_now - 3)))
    wb2.append((NAME[A], _when.said("And is answered.", _t_now - 2)))
    tg = ie._lord_talk_overheard(conn, C, R0, locations, player_id)
    check("E24 a silence of half an hour between two lines she heard is "
          "another conversation: only the tail of THIS talk is told",
          tg is not None and [ln["text"] for ln in tg["lines"]]
          == ["The new talk begins.", "And is answered."], str(tg))
    main.witnessed_history.clear()
    wb3 = main.witnessed_history.setdefault(C, [])
    wb3.append((PNAME, _when.said("Long ago.", _t_now - 200)))
    tg2 = ie._lord_talk_overheard(conn, C, R0, locations, player_id)
    check("E25 ...and when the newest line she heard is that old, nothing is "
          "told of it (the talk it belonged to is long over)",
          tg2 is not None and tg2["lines"] == [], str(tg2))
    main.witnessed_history.clear()
    main.active_parley_members = set()

    # =======================================================================
    # F. THE MENU AND THE ENGINE
    # =======================================================================
    print("\n--- F. the menu line, the schema, the intent ---")
    # Recast 2026-11-10 (prompt shortening): the menu line was reworded, so pin
    # the line's CONCEPT (it exists once, names TALK IN THE ROOM, asks for a
    # reason, shuts out a private talk), not its sentence.
    TALKLINE = next(ln for ln in ie.IDLE_STATIC_RULES.splitlines(True)
                    if ln.startswith("- talk:"))
    _jt_lines = [ln for ln in ie.IDLE_STATIC_RULES.splitlines(True)
                 if ln.startswith("- join_talk:")]
    MENU = _jt_lines[0] if _jt_lines else ""
    check("F1 the menu line is there, once, and carries the rule: TALK IN THE "
          "ROOM, a real reason, never a private talk, one speaker as target",
          len(_jt_lines) == 1 and "TALK IN THE ROOM" in MENU
          and "reason" in MENU and "private" in MENU
          and "one speaker" in MENU.lower())
    check("F2 ...immediately after the `talk` line, in 'For company and for "
          "other people'",
          bool(MENU) and ie.IDLE_STATIC_RULES.index(MENU)
          == ie.IDLE_STATIC_RULES.index(TALKLINE) + len(TALKLINE))
    check("F3 the schema's bare list names join_talk right after talk",
          "unwind | talk | join_talk | seek_company" in ie.IDLE_STATIC_SCHEMA)
    check("F4 INTENTS holds it, aliases fold into it, and no alias is a real "
          "intent",
          "join_talk" in ie.INTENTS
          and ie.normalize_intent("Join Talk") == "join_talk"
          and ie.normalize_intent("join_conversation") == "join_talk"
          and all(k not in ie.INTENTS for k in ie._INTENT_ALIASES))
    # the understudy never picks it
    picks = set()
    for i in range(300):
        c2 = dict(ctx_c)
        c2["now_min"] = de.now_abs(conn) + i * 7
        c2["cid"] = ALL[i % len(ALL)]
        try:
            d_ = ie._decide_understudy(c2)
            picks.add(d_.get("intent"))
        except Exception as exc:
            picks.add(f"error:{exc!r}"[:60])
    check("F5 the understudy never picks join_talk (300 draws, a talk in the "
          "room)", "join_talk" not in picks
          and not any(str(p).startswith("error") for p in picks), str(picks))
    # a decide call that names join_talk
    reset()
    ok, sc = open_scene()
    adv()
    adv()
    locations[C] = R0
    ctx_d = snapshot(C)
    fake.decision = {"reasoning": "a matter of my own", "intent": "join_talk",
                     "target": ctx_d["talk_in_room"][0]["names"][1],
                     "doing": "steps into the talk", "opening": OPEN_C,
                     "again_min": 20}
    dec = ie._decide_llm(fake, ctx_d)
    check("F6 a decide call that names join_talk keeps it and resolves the "
          "target from the people talking",
          dec["intent"] == "join_talk" and dec["target"]
          and dec["target"].get("cid") == B and dec["opening"] == OPEN_C,
          str(dec)[:300])
    check("F7 ...and the prompt it read carried TALK IN THE ROOM with what "
          "she heard",
          any("TALK IN THE ROOM" in u and "What you have heard so far:" in u
              for u in fake.seen_user))
    # the resolver finds one the room's crowd cut from co_present
    ctx_cut = dict(ctx_d)
    ctx_cut["co_present"] = []
    ctx_cut["talk_people"] = [{"cid": B, "name": NAME[B], "shown": NAME[B],
                               "stranger": False, "tags": [], "memory": None}]
    tgt, unresolved = ie._resolve_target(ctx_cut, NAME[B])
    check("F8 a soul named only among those talking still resolves "
          "(talk_people is in the pool)",
          tgt and tgt["cid"] == B and not unresolved)
    # the executor, end to end from a decision
    res_e2e = ie._execute(conn, fort, ctx_of(C), dict(dec, target={
        "cid": B, "name": NAME[B]}), locations, player_id, [])
    check("F9 ...and executing that decision seats her in the talk",
          res_e2e == "join_talk:scene" and C in npc_scene.member_cids(sc))

    # =======================================================================
    # G. THROUGH THE REAL PULSE
    # =======================================================================
    print("\n--- G. a decision applied by the pump, the pulse carrying it ---")
    from db import post_engine as _pe  # noqa: E402
    from db import romance_engine as rom  # noqa: E402
    _g_orig = (ie.priority_queue, _pe.souls_with_unanswered_mail, rom.date_due)
    ie.priority_queue = lambda *a, **k: []
    _pe.souls_with_unanswered_mail = lambda *a, **k: {}
    rom.date_due = lambda *a, **k: None

    def http_pulse():
        job = npc_scene.pending_job()
        if job is not None and job.started:
            wait_until(lambda: job.done, 20)
        main._last_pulse["t"] = 0.0
        return main.idle_pulse(main.IdlePulseRequest())

    try:
        reset(lord_room=R0)
        ie._paused["on"] = False
        ok, sc_g = open_scene()
        for _i in range(2):
            http_pulse()                       # the opening, then B's line
        ie._pending_decisions.append((ctx_of(C), decision_to(A, OPEN_C)))
        r_g = http_pulse()
        check("G1 a join_talk decision the pump applies seats her, and the "
              "same pulse's scene turn speaks her opening (an owed floor)",
              C in npc_scene.member_cids(sc_g)
              and OPEN_C in sc_g["lines"], f"{npc_scene.member_cids(sc_g)} "
              f"{sc_g['lines']}")
        flat_g = [ln for t_ in [r_g.get("scene_talk") or {}]
                  for ln in t_.get("lines", [])]
        check("G2 ...and the lord, standing there, was carried her bubble "
              "(her cid, her words)",
              any(ln["cid"] == C and ln["text"] == OPEN_C for ln in flat_g),
              str(r_g.get("scene_talk")))
        check("G3 ...and the league may not hand her an errand mid-sentence "
              "(she is in the slot's membership)",
              C in ie._parley_members())
        for _i in range(7):
            http_pulse()
        by_g = list(sc_g["line_by"])
        check("G4 the pulses go on with three speaking: she is in the "
              "rotation, nobody speaks twice running",
              by_g.count(C) >= 2
              and all(x != y for x, y in zip(by_g, by_g[1:])), str(by_g))
    finally:
        ie.priority_queue, _pe.souls_with_unanswered_mail, rom.date_due = \
            _g_orig

finally:
    try:
        fake.leave_for = None
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    except Exception:
        pass
    wait_until(lambda: not tick_engine._ambient_busy, 15)
    npc_scene.drop_job("probe over")
    npc_scene._scene = None
    ps.release_background()
    try:
        nk.unmask()
        main.fire_reckoning = _orig["reck"]
        main.generate_single_character_memory = _orig["mem"]
        main.active_parley_members = _orig["parley"]
        main.ai_client = _orig["ai"]
        main._admit_to_parley = _orig["admit"]
        ie._needs_fill = _orig["fill"]
        _dl.shut_in = _orig["shut"]
        _oe.active_order = _orig["active_order"]
    except Exception as _rx:
        print(f"[probe] restore failed: {_rx}")
    time.sleep(0.3)      # daemon threads

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
