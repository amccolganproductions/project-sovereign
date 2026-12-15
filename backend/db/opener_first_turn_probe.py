"""The seeker speaks first, IN the talk (PLAN_opener, user 2026-11-30).

"There shouldn't be a pre-empted starting line at all. They should simply get the
first go in the parley window, with the full context from the idle engine
decision to seek us out." A walk-up now opens the talk MUTE and her first word is
a real turn of the parley (/api/parley/interject {opener}): the whole parley
prompt, who stands in the room, her reason (DYN_ENTRY_REASON, first turn only)
and her own reckoning (DYN_SEEK_MIND, her first three real lines - user 11-30).

O1-O4   staging: the beat carries why + reasoning and no written line
O5-O9   /api/room: the entry event has no speech and `opener`; the talk is open
        with her reason, her reckoning and the pending opener (a reload reopens)
O10-O12 a first word that fails (FALLBACK_SPEECH) is not filed and tells nothing
O13-O18 her first real turn: the prompt carries the why, the reckoning and the
        room's other soul by name; the word she carried is told then, once
O19-O24 turns 2-4: the reason is gone at once, the reckoning rides turns 2-3
        and is gone on turn 4; nothing is told twice
G1-G13  the OPENFIX round (the two diff reviews, 11-30): an idle seek's reckoning
        never copied into its why (G1); the one-turn gate counts THIS talk's lines
        (G2); a late word filed nowhere (G4); every seeding site resets (G6); door
        entrances retried, narrated, not muted by the join directive (G3); a
        reload at his open door (G9); a hostile walk-up (G8); the town welcome once
        (G10); word told when SHOWN (G11); his own errand into a private talk (G13)
H1-H12  the OPENFIX2 round (the second-round reviews, 11-30): a held first line
        that walks out or ENDS the talk still tells her word when shown (H1/H2);
        one never shown is unfiled before memories read the talk (H3); a seeded
        invite resets the round (H4); errand returns skip the room ask and bring
        the fetched soul in by the door (G13/H5); the storm and hostile whys
        (H6); a retried door joiner keeps her entrance, directive and rail name
        (H7); her line count resets on re-admission (H8); the reopen replays
        this talk only (H9); welcome_pending (H10); a joiner's kept members are
        admitted and her farewell ends only her part (H11); the walk-up test
        travel reads (H12)
I1-I7   the OPENFIX3 round (the third-round reviews, 11-30): a held first line that
        ENDS the talk closes it only when shown, or without it when the hold is
        dropped, never twice, and a reload still finds it (I1); the fetched soul
        steps in only with the knock that brings her, once (I2); a swearing
        resumed over the excused lord's talk is a new talk (I3); one `left` (I6);
        sleep unfiles a held line before the Reckoning and resets the round (I7)

Boots the real main on a world COPY with a fake model that captures each prompt:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe opener_first_turn_probe
"""
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import word  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


ph.assert_single_identity()
conn = main.conn

fort, _n = pick_fort(conn)
prow = ph.rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id, p.name")
if not fort or not prow:
    print("SKIP: no staffed fort or no player in this world.")
    sys.exit(0)
player_id, PNAME = prow[0][0], prow[0][1]
chain = ph.fort_room_chain(conn, fort, want=2)
if not chain:
    print("SKIP: no rooms in this fort.")
    sys.exit(0)
R0 = chain[0]
ph.set_clock(conn, 11 * 60)
roster = de._load_roster(conn, fort)
souls = [m for m in roster if not m["is_placeholder"] and m["cid"] != player_id
         and not m.get("is_player") and npc_scene._fit_to_speak(conn, m["cid"])][:2]
if len(souls) < 2:
    print("SKIP: fewer than two enriched souls fit to speak.")
    sys.exit(0)
S, X = souls[0]["cid"], souls[1]["cid"]
NAME = {S: souls[0]["name"], X: souls[1]["name"]}
locations = main.character_locations
_now0 = de.now_abs(conn)
for a, b in ((S, X), (X, S), (S, player_id), (player_id, S), (player_id, X)):
    nk.ensure_knows_name(conn, a, b, "probe", _now0)

WHY = "the probe's reason: the north barn roof has fallen in"
REASON = "the probe's reckoning: he must hear it before the steward twists it"
EARLY_LINE = "A LINE WRITTEN BEFORE THE WALK, NEVER TO BE SAID"
SPOKEN = ["The barn roof is down, my lord.", "The beams were rotten through.",
          "I would have it mended before the snow.", "That is all my news."]


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class FakeClient:
    """A parley turn answers in shape (the next of SPOKEN) and its whole prompt is
    kept; `fail_next` makes the next one unparseable (FALLBACK_SPEECH)."""

    def __init__(self):
        self.prompts = []
        self.fail_next = False
        self.leave_next = False  # the next turn walks out (leave_room)
        self.say_next = None     # the next turn's words, when a check must find them
        self.on_call = None      # run once, mid-call (the lord leaves while she thinks)
        self.n = 0
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        msgs = kw.get("messages") or []
        if kw.get("max_tokens") != 900:
            raise RuntimeError("no model in a probe")
        self.prompts.append("\n".join(str(m.get("content") or "") for m in msgs))
        if self.on_call:
            _f, self.on_call = self.on_call, None
            _f()
        if self.fail_next:
            self.fail_next = False
            content = "the model lost its way"
        else:
            _say = self.say_next or SPOKEN[self.n % len(SPOKEN)]
            content = json.dumps({"thought": "probe", "action": "",
                                  "speech": _say,
                                  "stated_facts": {}, "leave_room": bool(self.leave_next),
                                  "whisper": False})
            self.leave_next = False
            self.say_next = None
            self.n += 1
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(message=_Msg(content))], usage=None)


fake = FakeClient()
TOLD = []
WIDS = []      # the word ids each telling was handed (review C7)
_orig = {"ai": getattr(main, "ai_client", None), "reck": main.fire_reckoning,
         "mem": main.generate_single_character_memory,
         "told": word.on_opening_delivered}


def opener_turn():
    return main.post_parley_interject(main.InterjectRequest(opener=S)) or {}


try:
    main.ai_client = fake
    main.fire_reckoning = lambda **kw: None
    main.generate_single_character_memory = lambda *a, **kw: None
    word.on_opening_delivered = (lambda conn_, cid, text, word_ids=None:
                                 TOLD.append((cid, text)) or WIDS.append(word_ids) or True)

    main._clear_parley_state()
    main.active_parley_members = set()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    del main.session_history[:]
    ie._notes.clear()
    ie._live_approaches.clear()
    for c in (S, X, player_id):
        locations[c] = R0
    now = de.now_abs(conn)

    # --- staging -------------------------------------------------------------
    res = ie._stage_arrival(
        conn, {"cid": S, "name": NAME[S], "fort_id": fort},
        {"why": WHY, "reasoning": REASON, "opening": EARLY_LINE, "urgent": True},
        locations, player_id, [], R0, True, now)
    check("O1 the seeker's arrival is staged", res == "seek_player", str(res))
    beats = ph.rows(conn, "MATCH (e:EventNode) WHERE e.template_key = 'approach_beat' "
                          "AND e.subject_id = $s AND e.state = 'scheduled' "
                          "RETURN e.detail ORDER BY e.abs_minute DESC", {"s": S})
    det = json.loads(beats[0][0]) if beats else {}
    check("O2 the beat carries no written line", "opening" not in det, str(det)[:300])
    check("O3 ...and keeps her why (kept even where a line was decided)",
          det.get("why") == WHY, str(det)[:300])
    check("O4 ...and her reckoning", det.get("reasoning") == REASON, str(det)[:300])

    # --- /api/room opens the talk mute --------------------------------------
    rp = main.get_room_details()
    ev = rp.get("entry_event") or {}
    check("O5 /api/room delivers her walk-up", ev.get("npc_id") == S, str(ev)[:300])
    check("O6 ...with no speech, and `opener` (her first word is asked for)",
          not ev.get("speech") and ev.get("opener") is True, str(ev)[:300])
    check("O7 the talk is open on her, her why her entry reason",
          S in main.active_parley_members
          and main.parley_entry_reason.get(S) == WHY, str(main.parley_entry_reason))
    check("O8 ...her reckoning held for her turns, and the talk waits on her",
          (main.parley_seek_context.get(S) or {}).get("reasoning") == REASON
          and main.parley_pending_opener == S,
          f"{main.parley_seek_context} {main.parley_pending_opener}")
    _re = main._pending_opener_reopen(player_id, R0, None)
    check("O9 a reload before her word reopens the box and asks again (N10)",
          bool(_re) and _re.get("pending_opener") == S and S in _re.get("parley", []),
          str(_re))
    check("O9b ...but not on the read that delivers the entry event itself",
          main._pending_opener_reopen(player_id, R0, ev) is None)

    # --- a first word that fails is nobody's line ----------------------------
    fake.fail_next = True
    r0 = opener_turn()
    check("O10 a failed first word is no turn, and is asked again",
          r0.get("spoke") is False and r0.get("retryable") is True, str(r0)[:300])
    check("O11 ...FALLBACK_SPEECH is not filed as her words",
          not any(main.FALLBACK_SPEECH in str(t) for _n, t in main.session_history),
          str(main.session_history)[-300:])
    check("O12 ...nothing she carried is told, and the talk still waits on her",
          not TOLD and main.parley_pending_opener == S, f"{TOLD}")

    # --- her first real turn ----------------------------------------------------
    r1 = opener_turn()
    t1 = r1.get("turn") or {}
    p1 = fake.prompts[-1] if fake.prompts else ""
    check("O13 her first word is a real turn of the talk",
          r1.get("spoke") is True and t1.get("winner_id") == S
          and t1.get("speech") == SPOKEN[0], str(r1)[:300])
    check("O14 her prompt carries how she came (DYN_ENTRY_REASON) with her why",
          "HOW YOU CAME INTO THIS TALK" in p1 and WHY in p1)
    check("O15 ...and what she came with (DYN_SEEK_MIND) with her reckoning",
          "WHAT YOU CAME WITH" in p1 and REASON in p1)
    check("O16 ...and the room's other soul, by name", NAME[X] in p1, NAME[X])
    check("O17 the written line was never said",
          EARLY_LINE not in p1 and not any(EARLY_LINE in str(t)
                                           for _n, t in main.session_history))
    check("O18 the word she carried is told on her first real line, once; the talk "
          "no longer waits", TOLD == [(S, SPOKEN[0])] and main.parley_pending_opener is None,
          f"{TOLD} {main.parley_pending_opener}")

    # --- turns 2-4 --------------------------------------------------------------
    pr = []
    for _i in range(3):
        main.session_history.append((PNAME, "Go on."))
        r_i = opener_turn()
        pr.append((r_i.get("spoke"), fake.prompts[-1] if fake.prompts else ""))
    check("O19 her next turns are spoken", all(sp is True for sp, _p in pr), str(pr)[:200])
    check("O20 the entry reason is first-turn only (gone on turn 2)",
          "HOW YOU CAME INTO THIS TALK" not in pr[0][1])
    check("O21 her reckoning rides turn 2", "WHAT YOU CAME WITH" in pr[0][1]
          and REASON in pr[0][1])
    check("O22 ...and turn 3", "WHAT YOU CAME WITH" in pr[1][1] and REASON in pr[1][1])
    check("O23 ...and is gone on turn 4", "WHAT YOU CAME WITH" not in pr[2][1]
          and S not in main.parley_seek_context)
    check("O24 nothing is told twice", len(TOLD) == 1, str(TOLD))

    # === OPENFIX (the two diff reviews, 11-30) ===============================
    from db import door_engine
    from db import errand_engine

    def fresh_talk():
        main._clear_parley_state()
        main.active_parley_members = set()
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
        ie._live_approaches.clear()
        door_engine._directed.clear()
        for c in (S, X, player_id):
            locations[c] = R0

    # G2/G6 the per-talk count, and every seeding site empties the seek state
    check("G2a her real lines in this talk are counted (4)",
          main.parley_talk_lines.get(S) == 4, str(main.parley_talk_lines))
    _ep0 = main.parley_epoch
    main._note_seek_opener(S, "x")
    main._reset_parley_round_state()
    check("G6a a talk seeded at ANY site (_reset_parley_round_state) empties the seek "
          "context, the pending opener and the line count, and bumps the epoch",
          not main.parley_seek_context and main.parley_pending_opener is None
          and not main.parley_talk_lines and main.parley_epoch == _ep0 + 1,
          f"{main.parley_seek_context} {main.parley_pending_opener} {main.parley_talk_lines}")
    main._note_seek_opener(S, "x")
    main.parley_talk_lines[S] = 1
    main._withdraw_from_parley(S, boost=False)
    check("G6b a seeker withdrawn from the talk takes her seek state with her",
          S not in main.parley_seek_context and main.parley_pending_opener is None
          and S not in main.parley_talk_lines)

    # G1 an ordinary idle seek (reasoning, no why) through _finish_found
    fresh_talk()
    REASON2 = "the probe's second reckoning: the steward must not hear of the ledger"
    sX = {"t_cid": player_id, "t_name": "the lord", "is_player": True, "hostile": False,
          "why": None, "reasoning": REASON2, "opening": None, "tone": None}
    resX = ie._finish_found(conn, fort, X, NAME[X], sX, locations, [], player_id, [],
                            de.now_abs(conn))
    bX = ph.rows(conn, "MATCH (e:EventNode) WHERE e.template_key = 'approach_beat' "
                       "AND e.subject_id = $s AND e.state = 'scheduled' "
                       "RETURN e.detail ORDER BY e.abs_minute DESC", {"s": X})
    dX = json.loads(bX[0][0]) if bX else {}
    check("G1a an idle seek's reckoning is never copied into its why",
          resX == "seek_player" and dX.get("reasoning") == REASON2
          and dX.get("why") and REASON2 not in str(dX.get("why")), f"{resX} {dX}")
    # G2: a line under her name already in the room's day transcript (an earlier
    # talk, a caption) does not count as speaking in THIS talk
    main.session_history.append((NAME[X], "*an earlier talk's line of hers*"))
    evX = (main.get_room_details() or {}).get("entry_event") or {}
    check("G1b ...her walk-up opens the talk on her", evX.get("npc_id") == X
          and evX.get("opener") is True, str(evX)[:200])

    # G4 the lord leaves while her first word is being written
    _told0, _sp0, _h0 = len(TOLD), fake.n, len(main.session_history)
    _w0 = {k: len(v) for k, v in main.witnessed_history.items()}
    fake.on_call = lambda: setattr(main, "parley_epoch", main.parley_epoch + 1)
    r_st = main.post_parley_interject(main.InterjectRequest(opener=X)) or {}
    check("G4 a first word that lands after the talk changed is dropped BEFORE it is "
          "filed, counted or told",
          r_st.get("spoke") is False and r_st.get("why") == "stale"
          and len(main.session_history) == _h0
          and all(len(v) == _w0.get(k, 0) for k, v in main.witnessed_history.items())
          and not main.parley_talk_lines.get(X) and len(TOLD) == _told0
          and main.parley_pending_opener == X,
          f"{r_st} {main.parley_talk_lines} {main.parley_pending_opener}")

    # G1/G2/G11 her first real turn, held by the client for her walk-up's end
    r_x1 = main.post_parley_interject(main.InterjectRequest(opener=X, defer_word=True)) or {}
    pX = fake.prompts[-1] if fake.prompts else ""
    _er_line = next((ln for ln in pX.splitlines() if "HOW YOU CAME INTO THIS TALK" in ln), "")
    check("G1c her reckoning rides her first turn (DYN_SEEK_MIND)",
          r_x1.get("spoke") is True and "WHAT YOU CAME WITH" in pX and REASON2 in pX,
          str(r_x1)[:200])
    check("G2b her entry reason rides it too, though her name is in the room's "
          "transcript - and it is not her reckoning", bool(_er_line)
          and REASON2 not in _er_line, _er_line[:200])
    check("G11a a HELD first word tells nothing yet; the talk still waits on it",
          len(TOLD) == _told0 and main.parley_pending_opener == X, f"{TOLD[_told0:]}")
    _rw = main._pending_opener_reopen(player_id, R0, None) or {}
    check("G11b a reload then reopens the box on the written word (not asked again)",
          _rw.get("pending_opener") == X and _rw.get("opener_written") is True, str(_rw)[:200])
    _sh1 = main._seek_opener_shown(conn, X)
    _sh2 = main._seek_opener_shown(conn, X)
    check("G11c shown: what she carried is told now, once; the talk no longer waits",
          _sh1.get("told") is True and _sh2.get("told") is False
          and TOLD[_told0:] == [(X, SPOKEN[(_sp0 + 1) % len(SPOKEN)])]
          and main.parley_pending_opener is None, f"{TOLD[_told0:]} {_sh1} {_sh2}")

    # G3 an entrance off the directed-line door into the live talk {lord, X}
    door_engine._directed.clear()
    door_engine.queue_directed_line(S, NAME[S], None, None, join_cid=S, room=R0,
                                    kind="knock", overheard=True, generate=True,
                                    word_ids=["probe_word_1"])
    fake.fail_next = True
    r_j = main.post_parley_interject(main.InterjectRequest()) or {}
    check("G3a an overheard joiner whose first word fails is handed back to be asked "
          "again (retry_opener), in the circle",
          r_j.get("spoke") is False and r_j.get("retry_opener") == S
          and S in main.active_parley_members, str(r_j)[:300])
    check("G3b ...and FALLBACK_SPEECH is never filed as her words",
          not any(main.FALLBACK_SPEECH in str(t) for _n, t in main.session_history))
    _told1 = len(TOLD)
    r_j2 = main.post_parley_interject(main.InterjectRequest(opener=S)) or {}
    check("G3c asked again she speaks, and the word her seek carried is told by its ids",
          r_j2.get("spoke") is True and TOLD[_told1:] and TOLD[-1][0] == S
          and WIDS[-1] == ["probe_word_1"], f"{r_j2.get('spoke')} {TOLD[_told1:]} {WIDS[-1:]}")
    main._withdraw_from_parley(S, boost=False)
    door_engine.queue_directed_line(S, NAME[S], None, None, join_cid=S, room=R0,
                                    kind="knock", generate=True)
    r_j3 = main.post_parley_interject(main.InterjectRequest()) or {}
    check("G3d a generated entrance is narrated as a join before her first word",
          r_j3.get("spoke") is True and any(e.get("kind") == "joined" and e.get("cid") == S
                                            for e in (r_j3.get("roster_events") or [])),
          str(r_j3.get("roster_events")))
    main._withdraw_from_parley(S, boost=False)
    door_engine._directed.clear()
    ie._knock_if_parley(S, player_id, shown_name=NAME[S], room=R0, why="w", errand=True)
    _q_err = list(door_engine._directed)
    door_engine._directed.clear()
    ie._knock_if_parley(S, player_id, shown_name=NAME[S], room=R0)
    _q_by = list(door_engine._directed)
    door_engine._directed.clear()
    check("G3e a seeker with an errand is no overhearing bystander (no join directive); "
          "a bystander who joins still is",
          _q_err and _q_err[-1].get("overheard") is False
          and _q_by and _q_by[-1].get("overheard") is True, f"{_q_err} {_q_by}")

    # G9 a reload while she waits across his open door
    main._note_seek_opener(X, "r")
    _R1 = chain[1] if len(chain) > 1 else R0
    main.door_parley.update({"cid": X, "room": _R1, "player": player_id,
                             "from_room": R0, "door_open": True, "status": "open"})
    locations[X] = _R1
    _rd = main._pending_opener_reopen(player_id, R0, None) or {}
    main.door_parley.clear()
    locations[X] = R0
    check("G9 the reopen payload carries her door partner (cid and name)",
          (_rd.get("door_parley") or {}).get("cid") == X
          and (_rd.get("door_parley") or {}).get("name"), str(_rd)[:300])

    # G8 a willed hostile arrival at a free lord opens on her first word
    fresh_talk()
    ph.set_clock(conn, 11 * 60 + 20)
    res_h = ie._stage_arrival(conn, {"cid": X, "name": NAME[X], "fort_id": fort},
                              {"why": "a wrong to settle", "reasoning": "r"},
                              locations, player_id, [], R0, False, de.now_abs(conn))
    evH = (main.get_room_details() or {}).get("entry_event") or {}
    check("G8 a hostile walk-up opens the talk on her first word, never the drama card",
          res_h == "confront_person" and evH.get("npc_id") == X
          and evH.get("opener") is True and evH.get("kind") == "approach"
          and "strides toward you" in str(evH.get("narration")), f"{res_h} {str(evH)[:300]}")

    # G10 the town welcome opens once, only while its beat waits
    fresh_talk()
    ph.set_clock(conn, 11 * 60 + 40)
    ie._stage_arrival(conn, {"cid": S, "name": NAME[S], "fort_id": fort},
                      {"why": "the town's welcome", "urgent": True,
                       "flags": {"town_welcome": True}},
                      locations, player_id, [], R0, True, de.now_abs(conn))
    _w1 = main._open_welcome_parley(conn, player_id, S)
    fresh_talk()
    _w2 = main._open_welcome_parley(conn, player_id, S)
    check("G10 the welcome opens its talk once; a spent welcome never opens again",
          bool(_w1) and _w1.get("opener_turn") is True and _w2 is None, f"{_w1} {_w2}")

    # G13 the lord's own errand is not turned away from a private talk
    fresh_talk()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {player_id, X}
    main.session_history.append((PNAME, "A word, low."))
    main.is_whispering = True
    ph.set_clock(conn, 12 * 60)
    # the REAL return payload (_finish_found's mini_dec): no "urgent" (review N7/C2)
    res_f = ie._stage_arrival(conn, {"cid": S, "name": NAME[S], "fort_id": fort},
                              {"why": "I fetched her", "fetched_cid": X,
                               "fetched_name": NAME[X]},
                              locations, player_id, [], R0, True, de.now_abs(conn))
    door_engine._directed.clear()
    res_r = ie._stage_arrival(conn, {"cid": S, "name": NAME[S], "fort_id": fort},
                              {"why": "a report",
                               "flags": {"errand_report": True}},
                              locations, player_id, [], R0, True, de.now_abs(conn))
    door_engine._directed.clear()
    main.is_whispering = False
    _rw_nf = errand_engine._report_why({"target_name": "Ann", "outcome": "not_found"}, True)
    check("G13 a summons the lord sent, and his page's report, come into a talk "
          "turned private; a failed fetch comes back with its why",
          res_f == "seek:knock" and res_r == "seek:knock"
          and "could not find Ann" in str(_rw_nf.get("why")), f"{res_f} {res_r} {_rw_nf}")
    # ...nor asked "press in or wait?" in an open room, which strips the summons
    fresh_talk()
    # no door play left over from G13 on her (a pending room ask returns None and
    # lets the arrival fall through to the knock whatever the skip flags say)
    for _k in ("door", "door_ask"):
        ie._note(S).pop(_k, None)
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {player_id, X}
    main.session_history.append((PNAME, "Go on."))
    ph.set_clock(conn, 12 * 60 + 10)
    res_f2 = ie._stage_arrival(conn, {"cid": S, "name": NAME[S], "fort_id": fort},
                               {"why": "I fetched her", "fetched_cid": X,
                                "fetched_name": NAME[X]},
                               locations, player_id, [], R0, True, de.now_abs(conn))
    door_engine._directed.clear()
    for _k in ("door", "door_ask"):
        ie._note(S).pop(_k, None)
    res_r2 = ie._stage_arrival(conn, {"cid": S, "name": NAME[S], "fort_id": fort},
                               {"why": "a report", "flags": {"errand_report": True}},
                               locations, player_id, [], R0, True, de.now_abs(conn))
    door_engine._directed.clear()
    check("G13b ...and in an open room his summons and his page's report knock, never "
          "the room ask that held them an hour and stripped the summons",
          res_f2 == "seek:knock" and res_r2 == "seek:knock", f"{res_f2} {res_r2}")

    # === OPENFIX2 (the second-round reviews, 11-30) ===========================
    import parley_turn as _ptm
    from db import town_welcome as _tw
    import arrivals_api as _aa
    _orig.update(resolve=_ptm.resolve_turn, csm=main.close_scene_memories,
                 tw=(_tw._chain, _tw.where_of, _tw._type_of, _tw.welcome_today),
                 aa_live=_aa._live, react=(door_engine.queue_directed_line,
                                           ie._stage_arrival))
    END_NEXT = {"on": False}

    def _resolve_wrap(*a, **kw):
        t = _orig["resolve"](*a, **kw)
        if END_NEXT["on"] and isinstance(t, dict) and not t.get("stale"):
            END_NEXT["on"] = False
            t["end_parley_requested"] = True      # her [farewell]
        return t
    _ptm.resolve_turn = _resolve_wrap
    HELD = lambda: getattr(main, "parley_held_words", None) or {}  # noqa: E731

    def seek_talk(seeker, others=()):
        fresh_talk()
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
        main.active_parley_members = {player_id, seeker, *others}
        main._reset_parley_round_state()
        main._note_seek_opener(seeker, "the held reckoning", word_ids=["probe_word_h"])

    def filed(text):
        return (any(text in str(t) for _n, t in main.session_history),
                any(text in str(t) for _wl in main.witnessed_history.values()
                    for _n, t in _wl))

    # H1 a held first line that WALKS OUT of a talk that goes on (N2/C1)
    seek_talk(S, (X,))
    _t0 = len(TOLD)
    fake.leave_next = True
    fake.say_next = "H1 the held line that walks out"
    r_h1 = main.post_parley_interject(main.InterjectRequest(opener=S, defer_word=True)) or {}
    check("H1a a held first line that walks out is still held for his walk-up's end, "
          "untold, and the talk goes on",
          r_h1.get("spoke") is True and not r_h1.get("ended")
          and S not in main.active_parley_members and S in HELD()
          and len(TOLD) == _t0, f"{str(r_h1)[:200]} {HELD()}")
    check("H1b ...her seek state went with her out of the circle (C5)",
          S not in main.parley_seek_context and main.parley_pending_opener != S,
          f"{main.parley_seek_context}")
    _sh = main._seek_opener_shown(conn, S)
    check("H1c ...shown, the word she carried is told, by its ids",
          _sh.get("told") is True and TOLD[_t0:] == [(S, "H1 the held line that walks out")]
          and WIDS[-1] == ["probe_word_h"], f"{_sh} {TOLD[_t0:]} {WIDS[-1:]}")

    # H2 a held first line that ENDS the talk ([farewell], one-on-one)
    seek_talk(S)
    _t0 = len(TOLD)
    END_NEXT["on"] = True
    fake.say_next = "H2 the held farewell"
    r_h2 = main.post_parley_interject(main.InterjectRequest(opener=S, defer_word=True)) or {}
    check("H2a a held first line that ends the talk is still held past the close, untold",
          r_h2.get("spoke") is True and r_h2.get("ended") is True and S in HELD()
          and len(TOLD) == _t0, f"{str(r_h2)[:200]} {HELD()}")
    _sh = main._seek_opener_shown(conn, S)
    check("H2b ...shown, the word she carried is told",
          _sh.get("told") is True and TOLD[_t0:] == [(S, "H2 the held farewell")], f"{TOLD[_t0:]}")

    # H3 a held first line never shown: unfiled before the memories read the talk (C4)
    seek_talk(S, (X,))
    _t0 = len(TOLD)
    fake.say_next = "H3 the line he never saw"
    main.post_parley_interject(main.InterjectRequest(opener=S, defer_word=True))
    _f_before = filed("H3 the line he never saw")
    SEEN_AT_MEM = []
    main.close_scene_memories = lambda tag="close": SEEN_AT_MEM.append(
        filed("H3 the line he never saw"))
    main.post_parley_leave()
    main.close_scene_memories = _orig["csm"]
    check("H3a a held first line he left before seeing is unfiled BEFORE the memories "
          "read the talk (transcript and the room's ears), and tells nothing",
          _f_before == (True, True) and SEEN_AT_MEM and SEEN_AT_MEM[0] == (False, False)
          and filed("H3 the line he never saw") == (False, False)
          and len(TOLD) == _t0 and S not in HELD(),
          f"{_f_before} {SEEN_AT_MEM} {filed('H3 the line he never saw')} {TOLD[_t0:]}")
    seek_talk(S, (X,))
    fake.say_next = "H3 the line a new talk overtook"
    main.post_parley_interject(main.InterjectRequest(opener=S, defer_word=True))
    main._reset_parley_round_state()
    check("H3b ...and so is one a newly seeded talk overtook",
          filed("H3 the line a new talk overtook") == (False, False) and S not in HELD(),
          str(filed("H3 the line a new talk overtook")))

    # H4 a talk seeded by an invite into an unspoken box resets the round (N8/C9)
    fresh_talk()
    main._note_seek_opener(S, "a stale reckoning")
    _ep = main.parley_epoch
    try:
        main.post_parley_invite(main.ParleyInviteRequest(npc_id=X, with_members=[S]))
    except Exception as _ivx:
        print(f"[probe] invite raised: {_ivx}")
    check("H4 an invite that seeds a talk empties the seek state and bumps the epoch",
          not main.parley_seek_context and main.parley_epoch > _ep
          and {S, X} <= set(main.active_parley_members),
          f"{main.parley_seek_context} {main.parley_epoch} {_ep} {main.active_parley_members}")

    # H5 the page home by the door of a live talk brings the soul he fetched (C2)
    fresh_talk()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {player_id}
    main.session_history.append((PNAME, "Bring her to me."))
    errand_engine._errands["probe_fetch"] = {
        "actor": S, "principal": player_id, "kind": "fetch", "outcome": "accepted",
        "target": X, "stage": "done", "done_min": de.now_abs(conn)}
    door_engine.queue_directed_line(S, NAME[S], None, None, join_cid=S, room=R0,
                                    kind="knock", generate=True, why="I fetched her",
                                    fetched_cid=X)
    r_h5 = main.post_parley_interject(main.InterjectRequest()) or {}
    check("H5 the page's entrance admits the soul he brought, and she is seen to join",
          r_h5.get("spoke") is True and {S, X} <= set(main.active_parley_members)
          and any(e.get("kind") == "joined" and e.get("cid") == X
                  for e in (r_h5.get("roster_events") or [])),
          f"{main.active_parley_members} {r_h5.get('roster_events')}")
    # I2 (round 3, N2/C2) ...and ONLY her, ONCE: she has left the talk; the page knocks
    # again on other business, then with the same homecoming a second time
    main._withdraw_from_parley(X, boost=False)
    main._withdraw_from_parley(S, boost=False)
    door_engine.queue_directed_line(S, NAME[S], None, None, join_cid=S, room=R0,
                                    kind="knock", generate=True, why="another matter")
    main.post_parley_interject(main.InterjectRequest())
    _i2a = X in main.active_parley_members
    main._withdraw_from_parley(S, boost=False)
    door_engine.queue_directed_line(S, NAME[S], None, None, join_cid=S, room=R0,
                                    kind="knock", generate=True, why="I fetched her",
                                    fetched_cid=X)
    main.post_parley_interject(main.InterjectRequest())
    _i2b = X in main.active_parley_members
    errand_engine._errands.pop("probe_fetch", None)
    door_engine._directed.clear()
    ie._knock_if_parley(S, player_id, shown_name=NAME[S], room=R0, why="w", errand=True,
                        fetched_cid=X)
    _i2q = list(door_engine._directed)
    door_engine._directed.clear()
    check("I2 a later knock of the page's on other business never drags the soul he "
          "once fetched back in, nor the same homecoming twice; the knock carries whom "
          "it brings",
          not _i2a and not _i2b and _i2q and _i2q[-1].get("fetched_cid") == X,
          f"{_i2a} {_i2b} {_i2q[-1:]}")

    # H6 the storm says she was turned away and pushed past the page (N10/C10)
    CAP = []
    door_engine.queue_directed_line = lambda *a, **kw: CAP.append(("q", kw.get("why")))
    ie._stage_arrival = lambda c, ctx, dec, *a, **kw: CAP.append(("s", dec.get("why")))
    _rec = {"id": "probe_storm", "seeker": S, "seeker_name": NAME[S],
            "seeker_shown": NAME[S], "page": X, "page_name": NAME[X], "fort": fort,
            "lord_room": R0, "threshold_room": R0, "why": "a debt unpaid",
            "reasoning": "r", "decision": {}}
    try:
        fresh_talk()
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
        main.active_parley_members = {player_id, X}
        door_engine._resolve_react(conn, dict(_rec), "storm", "", locations, player_id,
                                   [], de.now_abs(conn))
        main.active_parley_members = set()
        door_engine._resolve_react(conn, dict(_rec, why=None), "storm", "", locations,
                                   player_id, [], de.now_abs(conn))
    except Exception as _stx:
        print(f"[probe] storm raised: {_stx}")
    door_engine.queue_directed_line, ie._stage_arrival = _orig["react"]
    _STORM = "turned away at the lord's door and pushed past the page"
    check("H6a a storm into his talk and into a free lord both say how she came in - "
          "with her errand, or without one",
          len(CAP) == 2 and CAP[0][0] == "q" and _STORM in str(CAP[0][1])
          and "a debt unpaid" in str(CAP[0][1])
          and CAP[1][0] == "s" and _STORM in str(CAP[1][1]), str(CAP))
    fresh_talk()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {player_id, X}
    main.session_history.append((PNAME, "Go on."))
    door_engine.queue_directed_line(S, NAME[S], None, None, join_cid=S, room=R0,
                                    hostile=True, generate=True)
    main.post_parley_interject(main.InterjectRequest())
    check("H6b a hostile entrance with no why at all still knows how she came",
          main.parley_entry_reason.get(S) == "you came to have it out with the lord",
          str(main.parley_entry_reason.get(S)))

    # H7 a retried door joiner keeps her entrance, her directive and her name (N9/C6)
    fresh_talk()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {player_id, X}
    main.session_history.append((PNAME, "Go on."))
    door_engine.queue_directed_line(S, NAME[S], None, None, join_cid=S, room=R0,
                                    kind="knock", overheard=True, generate=True)
    fake.fail_next = True
    r_h7a = main.post_parley_interject(main.InterjectRequest()) or {}
    r_h7b = main.post_parley_interject(main.InterjectRequest(opener=S)) or {}
    p7 = fake.prompts[-1] if fake.prompts else ""
    check("H7a the failed entrance hands back her place on the rail, by name",
          r_h7a.get("retry_opener") == S
          and any(m.get("cid") == S for m in (r_h7a.get("roster") or [])),
          str(r_h7a)[:300])
    check("H7b ...and the retry narrates her join and keeps the join directive",
          r_h7b.get("spoke") is True
          and any(e.get("kind") == "joined" and e.get("cid") == S
                  for e in (r_h7b.get("roster_events") or []))
          and main.OVERHEARD_JOIN_DIRECTIVE[:60] in p7,
          f"{r_h7b.get('roster_events')} directive={main.OVERHEARD_JOIN_DIRECTIVE[:60] in p7}")

    # H8 back into the same talk with a new reason: her line count restarts (C5)
    main.parley_talk_lines[X] = 2
    main.active_parley_members.discard(X)        # a door that bypasses the withdraw
    main._admit_to_parley(X, why="you came back with the lord's answer")
    check("H8 re-admitted with a new reason, her next line is a first one again",
          not main.parley_talk_lines.get(X), str(main.parley_talk_lines))

    # H9 the reopen replays THIS talk, never the day's closed talks before it (C8)
    fresh_talk()
    main.session_history.append((NAME[X], "H9 a line of an earlier, closed talk"))
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {player_id, S}
    main._reset_parley_round_state()
    main._note_seek_opener(S, "r")
    main.session_history.append(("Narrator", "*H9 this talk's own caption*"))
    _r9 = main._pending_opener_reopen(player_id, R0, None) or {}
    _t9 = json.dumps(_r9.get("transcript") or [])
    check("H9 a reload's reopen carries this talk's lines only",
          "H9 this talk" in _t9 and "earlier, closed talk" not in _t9, _t9[:300])

    # H10 the town welcome is pending only while its beat waits (N3/C3)
    _tw._chain = lambda c, n, hops=8: ["probe_town"]
    _tw.where_of = lambda c, cid, locs=None: "probe_town"
    _tw._type_of = lambda c, n: "Settlement"
    _tw.welcome_today = lambda c, n, now: {"head": S, "state": "offered"}
    _aa._live = lambda: conn
    fresh_talk()
    ph.set_clock(conn, 12 * 60 + 30)
    ie._stage_arrival(conn, {"cid": S, "name": NAME[S], "fort_id": fort},
                      {"why": "the town's welcome", "urgent": True,
                       "flags": {"town_welcome": True}},
                      locations, player_id, [], R0, True, de.now_abs(conn))
    _o1 = (_aa.arrivals_town_hall_offer() or {}).get("offer") or {}
    main._open_welcome_parley(conn, player_id, S)
    _o2 = (_aa.arrivals_town_hall_offer() or {}).get("offer") or {}
    _tw._chain, _tw.where_of, _tw._type_of, _tw.welcome_today = _orig["tw"]
    _aa._live = _orig["aa_live"]
    check("H10 the hall's offer says the welcome waits, and not once it is spoken",
          _o1.get("welcome_pending") is True and _o2.get("head") == S
          and _o2.get("welcome_pending") is False, f"{_o1} {_o2}")

    # H11 a walk-up who joined his open box: its souls admitted with her first word,
    # and her farewell ends only her part (C7)
    fresh_talk()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {player_id, S}      # X: in his box, not the server's
    main._reset_parley_round_state()
    main._note_seek_opener(S, "r")
    END_NEXT["on"] = True
    r_h11 = main.post_parley_interject(
        main.InterjectRequest(opener=S, with_members=[X])) or {}
    check("H11 the box's own soul is admitted before her word, and her farewell leaves "
          "the talk his",
          r_h11.get("spoke") is True and not r_h11.get("ended")
          and X in main.active_parley_members and S not in main.active_parley_members
          and any(e.get("kind") == "left" and e.get("cid") == S
                  for e in (r_h11.get("roster_events") or [])),
          f"{str(r_h11)[:200]} {main.active_parley_members}")

    # H12 the walk-up test travel's entry-pending reads: a willed hostile beat too (N11)
    _hb = ph.rows(conn, "MATCH (e:EventNode) WHERE e.template_key = 'confrontation_beat' "
                        "AND e.subject_id = $s AND e.detail CONTAINS 'willed_arrival' "
                        "RETURN e.id LIMIT 1", {"s": X})
    _wu = getattr(main, "_walkup_scene", None)
    check("H12 a willed hostile beat is a walk-up to the travel check as to the room read",
          bool(_hb) and _wu is not None
          and _wu(conn, {"template": "confrontation_beat", "event_id": _hb[0][0]}) is True
          and _wu(conn, {"template": "approach_beat", "event_id": "x"}) is True
          and _wu(conn, None) is False, f"{_hb}")

    # === OPENFIX3 (the third-round reviews, 11-30) ============================
    LINE = {"t": ""}
    MEM = []
    main.close_scene_memories = lambda tag="close": MEM.append((tag, filed(LINE["t"])))

    def mode():
        return ph.rows(conn, "MATCH (g:GameState) RETURN g.current_mode")[0][0]

    def held_farewell(text, walk_out=False):
        seek_talk(S)
        MEM.clear()
        END_NEXT["on"] = not walk_out
        fake.leave_next = walk_out
        LINE["t"] = fake.say_next = text
        return main.post_parley_interject(
            main.InterjectRequest(opener=S, defer_word=True)) or {}

    # I1 a held first line that ENDS the talk: the one close waits on it (Neon1/Carbon1)
    _t0 = len(TOLD)
    r_i1 = held_farewell("I1 the held farewell")
    _ri1 = main._pending_opener_reopen(player_id, R0, None) or {}
    check("I1a a held first line that ends the talk closes nothing yet (no memories, the "
          "talk still the server's), and a reload reopens it on the written line, ended",
          r_i1.get("ended") is True and not MEM and mode() == "parley"
          and player_id in main.active_parley_members and S in HELD()
          and _ri1.get("pending_opener") == S and _ri1.get("opener_written") is True
          and _ri1.get("ended") is True and len(TOLD) == _t0,
          f"{str(r_i1)[:120]} {MEM} {mode()} {_ri1.get('ended')}")
    _s1 = main._seek_opener_shown(conn, S)
    _s2 = main._seek_opener_shown(conn, S)
    check("I1b shown: her word is told and THEN the talk closes, once, its memories "
          "reading her line",
          _s1 == {"told": True, "ended": True} and _s2 == {"told": False, "ended": False}
          and TOLD[_t0:] == [(S, "I1 the held farewell")] and len(MEM) == 1
          and MEM[0][1][0] is True and mode() == "solo"
          and not main.active_parley_members and S not in HELD(), f"{_s1} {_s2} {MEM}")
    _t0 = len(TOLD)
    held_farewell("I1c the farewell never shown")
    _d1 = main._seek_opener_shown(conn, S, dropped=True)
    check("I1c the hold dropped: her line unfiled BEFORE the memories, the talk closed "
          "without it, nothing told",
          _d1 == {"told": False, "ended": True} and len(MEM) == 1
          and MEM[0][1] == (False, False) and filed(LINE["t"]) == (False, False)
          and len(TOLD) == _t0 and mode() == "solo", f"{_d1} {MEM}")
    held_farewell("I1d the farewell he left on")
    main.post_parley_leave()
    _late = main._seek_opener_shown(conn, S)
    check("I1d he leaves first: the leave's close unfiles it before its memories, and a "
          "late 'shown' closes nothing twice and tells nothing",
          len(MEM) == 1 and MEM[0][1][0] is False
          and _late == {"told": False, "ended": False} and len(TOLD) == _t0, f"{MEM} {_late}")
    r_i1e = held_farewell("I1e the held line that walks out of the talk", walk_out=True)
    _ri1e = main._pending_opener_reopen(player_id, R0, None) or {}
    check("I1e a held first line that walks out of a one-on-one: ended, unclosed, and a "
          "reload still finds it (she is out of the circle)",
          r_i1e.get("ended") is True and not MEM and _ri1e.get("pending_opener") == S
          and _ri1e.get("ended") is True and S in (_ri1e.get("parley") or []),
          f"{str(r_i1e)[:120]} {MEM} {_ri1e}")
    _s_e = main._seek_opener_shown(conn, S)
    check("I1f ...shown, it closes then", _s_e.get("ended") is True and mode() == "solo",
          str(_s_e))
    main.close_scene_memories = _orig["csm"]

    # I6 a farewell that also walks out of a talk that goes on: one `left` (C4)
    seek_talk(S, (X,))
    END_NEXT["on"] = True
    fake.leave_next = True
    r_i6 = main.post_parley_interject(main.InterjectRequest(opener=S)) or {}
    _lefts = [e for e in (r_i6.get("roster_events") or [])
              if e.get("kind") == "left" and e.get("cid") == S]
    check("I6 her leaving is told once", r_i6.get("spoke") is True and len(_lefts) == 1,
          str(r_i6.get("roster_events")))

    # I3 a swearing resumed over the excused lord's talk with the same soul (N3)
    import swearing_api as _swa
    import parley_session as _psx
    _PSK = ("formal_is_swearing", "formal_live", "formal_excused_at", "rejoin_board",
            "formal_room", "formal_seated", "swearing_state", "formal_state")
    _ps_orig = {k: getattr(_psx, k) for k in _PSK}
    _EXC = {"at": 1}

    def _resume():
        try:
            _swa.swearing_convene(_swa.SwearingConveneBody())
        except Exception as _swx:
            print(f"[probe] swearing resume raised (after the seeding): {_swx}")
    try:
        _psx.formal_is_swearing = lambda: True
        _psx.formal_live = lambda: True
        _psx.formal_excused_at = lambda: _EXC["at"]
        _psx.rejoin_board = lambda: None
        _psx.formal_room = lambda: R0
        _psx.formal_seated = lambda: [S]
        _psx.swearing_state = lambda: {}
        _psx.formal_state = lambda: {}
        seek_talk(S)
        main.parley_entry_reason[S] = "her own walk-up's reason"
        _ep3 = main.parley_epoch
        _resume()
        _i3a = (main.parley_epoch > _ep3, dict(main.parley_seek_context),
                main.parley_pending_opener, main.parley_entry_reason.get(S))
        _EXC["at"] = None
        main.parley_entry_reason[S] = "the swearing's kept reason"
        _ep3b = main.parley_epoch
        _resume()
        _i3b = (main.parley_epoch == _ep3b, main.parley_entry_reason.get(S))
    finally:
        for _k, _v in _ps_orig.items():
            setattr(_psx, _k, _v)
    check("I3a a swearing resumed over the excused lord's talk with the SAME soul is a "
          "new talk: epoch bumped, her seek state and her walk-up's reason gone",
          _i3a[0] and not _i3a[1] and _i3a[2] is None
          and _i3a[3] == "you were called to the swearing of fealty", str(_i3a))
    check("I3b ...while a reload resuming the same swearing keeps it", _i3b[0]
          and _i3b[1] == "the swearing's kept reason", str(_i3b))

    # I7 sleep out of a held walk-up: unfiled before the Reckoning, the round reset (C6)
    seek_talk(S, (X,))
    LINE["t"] = fake.say_next = "I7 the line he slept on"
    main.post_parley_interject(main.InterjectRequest(opener=S, defer_word=True))
    _f7 = filed(LINE["t"])
    RECK = []
    main.fire_reckoning = lambda **kw: RECK.append(filed(LINE["t"]))
    _ep7 = main.parley_epoch
    try:
        main.post_end_scene(main.EndSceneRequest(forced=True))
    except Exception as _esx:
        print(f"[probe] end-scene raised: {_esx}")
    main.fire_reckoning = lambda **kw: None
    check("I7 asleep out of a held walk-up: her line unfiled before the Reckoning, the "
          "talk's round state reset (epoch, seek state, pending opener)",
          _f7[0] is True and RECK and RECK[0][0] is False and main.parley_epoch > _ep7
          and not main.parley_seek_context and main.parley_pending_opener is None
          and S not in HELD(), f"{_f7} {RECK} {main.parley_seek_context}")
finally:
    try:
        main._clear_parley_state()
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
        main.ai_client = _orig["ai"]
        main.fire_reckoning = _orig["reck"]
        main.generate_single_character_memory = _orig["mem"]
        word.on_opening_delivered = _orig["told"]
        if "resolve" in _orig:
            import parley_turn as _ptr
            _ptr.resolve_turn = _orig["resolve"]
            main.close_scene_memories = _orig["csm"]
        errand_engine._errands.pop("probe_fetch", None)
    except Exception as _rx:
        print(f"[probe] restore failed: {_rx}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
