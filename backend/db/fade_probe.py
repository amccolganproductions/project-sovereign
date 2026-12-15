"""
Fade probe — FADE TO BLACK (Epic B4, user 2026-09-27), and the walk-off.

What this pins:

  S. The "Intimate scenes" setting defaults to `fade`, and writing it MERGES
     into machine_settings.json (other keys survive); the endpoints agree.
  1. An accepted be_intimate (the lord's offer, taken in her reply) under
     fade: asks how far first (the how_far banner); answering withdraw:
     one world_clock.advance of 60 minutes (reason "intimacy"), the canned
     passage on the wire (phase after), the partner's memory written
     through memory_gen.write_moment, the "an hour passes" beat in the
     transcript, the hold ended, and NO roll. The passage call rides the
     background slot.
  2. An accepted lie_together with the lord as the MAN: no fade yet — the
     `fade_choice` banner — and no roll; his pick through /api/parley/fade:
     `finish` -> one roll at PLAYER_ACT_P, `withdraw` -> one roll at
     PLAYER_ACT_P * WITHDRAW_CONCEPTION_FACTOR.
  3. The NPC as the man (her lie_together TAKEN by the lord, the take path):
     the passage's `finish` is honoured (a canned withdraw -> the reduced
     roll), the fade reads before the reply.
  4. Under `play` nothing fades (the intimate hold stands, no hour passes).
  5. A refusal never fades.
  6. No model: a plain fade line, and the hour still passes.
  7. The walk-off: the lord walking > 1.5 m ends a hold (a walk, through
     bind_gate.moved); a coupling ended so never rolls; a fresh bind (the
     staging walk) and a short step are left alone.
  8. The child deed's gate (handshake.lie_together_open): under fade a
     TENDER hold opens lie_together (her offer enum, the pair payload, his
     chip taken into a coupling that fades, her offer his chip, the settle);
     under play a tender hold is shut (refused `not_intimate`) and an
     intimate one open; with no hold shared it is shut in both modes.
  9. The how_far banner (finish -> lie together): consented -> coupling
     (the finish banner if lord is the man), declined -> only intimate
     (declined="lie_together").

The LLM is a fake: the fade call (FADE_SYS) gets a canned passage; every
other call a canned structured turn. Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe fade_probe
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import player_api      # noqa: E402
import world_clock     # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import pose_book             # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import memory_gen            # noqa: E402
from db import fade_scene            # noqa: E402
from db import fade_flow             # noqa: E402
from db.ages import is_infant        # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# ---------------------------------------------------------------------------
# The setting — on a scratch settings file, never the machine's own.
# ---------------------------------------------------------------------------
_work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or os.environ["SOVEREIGN_WORLD_DIR"]
os.makedirs(_work, exist_ok=True)
main.MACHINE_SETTINGS_FILE = os.path.join(_work, "fade_probe_machine_settings.json")
if os.path.exists(main.MACHINE_SETTINGS_FILE):
    os.remove(main.MACHINE_SETTINGS_FILE)
check("S1. with no settings file the setting is 'fade'",
      main.read_intimacy_setting() == "fade"
      and main.get_intimacy_mode()["saved"] == "fade")
main.world_manager.write_json_atomic(main.MACHINE_SETTINGS_FILE,
                                     {"perf_mode": "balanced",
                                      "portraits": False})
main.set_intimacy_mode(main.IntimacyModeRequest(mode="play"))
_saved = main.world_manager._read_json(main.MACHINE_SETTINGS_FILE) or {}
check("S2. writing it MERGES (perf_mode and portraits survive)",
      _saved.get("intimate_scenes") == "play"
      and _saved.get("perf_mode") == "balanced"
      and _saved.get("portraits") is False
      and main.read_intimacy_setting() == "play")
try:
    main.set_intimacy_mode(main.IntimacyModeRequest(mode="lewd"))
    check("S3. an unknown mode is refused", False)
except main.HTTPException as _e:
    check("S3. an unknown mode is refused (400)", _e.status_code == 400)
main.write_intimacy_setting("fade")

# ---------------------------------------------------------------------------
# The stage: the player's keep room, a woman and a man, a two-place bed.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
check("0. the player stands in a keep room", bool(ROOM))

_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 18 * 365
    except Exception:
        return False


_grown_all = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob, c.gender ORDER BY c.id") if _grown(r[2])]
F = next(r for r in _grown_all if (r[3] or "") == "Female")
M = next(r for r in _grown_all if (r[3] or "") == "Male")
FID, MID = F[0], M[0]
_pgender0 = rows("MATCH (c:Character {id: $p}) RETURN c.gender",
                 {"p": pid})[0][0]


def set_player_gender(g):
    conn.execute("MATCH (c:Character {id: $p}) SET c.gender = $g",
                 {"p": pid, "g": g})


for _cid in (FID, MID):
    move_engine._write_both(_cid, ROOM)
for _cid in (FID, MID, pid):
    pose_book.release(conn, _cid)

BED = "loc_fadeprobe_bed"
probe_fixtures.create_cypher(conn,
    "CREATE (a:LocationNode {id: $id, name: 'Probe Bed', type: 'AssetPoint', "
    "x: 0.0, y: 0.0, elevation: 0.0, local_x: 1.0, local_y: 0.0, "
    "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
    {"id": BED, "b": json.dumps({"yaw": 0.0})})
conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
             "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": BED})


# ---------------------------------------------------------------------------
# The fake LLM: the fade call gets its passage; everything else a turn.
# ---------------------------------------------------------------------------
class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


CANNED = {"passage": "The fire burned low while the linen held the warmth "
                     "of them, and the hour went by unhurried.",
          "after": "They lay tangled and quiet as the candle guttered.",
          "finish": None}


class _Fake:
    def __init__(self, turn, fade=None):
        self.calls = []
        self.fade_calls = []
        self.turn = turn
        self.fade = CANNED if fade is None else fade
        outer = self

        class _Comp:
            def create(self, **kw):
                msgs = kw.get("messages") or []
                if msgs and msgs[0].get("content") == fade_scene.FADE_SYS:
                    outer.fade_calls.append(kw)
                    f = outer.fade
                    return _Resp(f if isinstance(f, str) else json.dumps(f))
                outer.calls.append(kw)
                return _Resp(json.dumps(outer.turn))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=(), speech="Aye.", beat="", reply=None):
    t = {"thought": "t"}
    if reply is not None:
        t["reply_to_offer"] = reply
    t.update({"acts": list(acts), "speech": speech, "beat": beat,
              "feelings": [], "mood": None, "voice": "normal",
              "leave_room": False, "order": None, "resolve": None,
              "order_response": None, "note_to_self": None,
              "stated_facts": {}, "change_clothing": None})
    return t


# Spies: the conception roll (never rolls for real), the clock, the memory.
_conceive = []


def _spy_ac(*a, **kw):
    _conceive.append((a, kw))
    return None


lc.attempt_conception = _spy_ac
_advances = []
_orig_adv = world_clock.advance


def _spy_adv(conn_, minutes, **kw):
    _advances.append((kw.get("reason"), minutes))
    return _orig_adv(conn_, minutes, **kw)


world_clock.advance = _spy_adv
_moments = []
_orig_moment = memory_gen.write_moment


def _spy_moment(conn_, owner, summary, importance, now_min, **kw):
    _moments.append((owner, summary, importance, kw.get("about_id")))
    return _orig_moment(conn_, owner, summary, importance, now_min, **kw)


memory_gen.write_moment = _spy_moment


def reset_talk(member):
    ie.clear_held_poses()
    for _c in (FID, MID):
        ie._notes.pop(_c, None)
    # HARNESS (northwatchmoor, 2026-10-27): the clock advances between sections
    # and a resident (a councillor, say) walks off to his post; the talk needs
    # both souls back in the stage room.
    for _c in (FID, MID):
        move_engine._write_both(_c, ROOM)
    for _c in (FID, MID, pid):
        pose_book.release(conn, _c)
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, member}
    main.turns_since_last_speech = {member: 0}
    main.pending_join_requests = set()
    main.session_history = [("Lord", "Come here.")]
    main.witnessed_history = {}
    main.summarized_characters = set()
    main.bed_rolled_with.clear()
    main.intimacy_begun_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None
    fade_flow._pending.clear()
    _conceive.clear()
    _advances.clear()
    _moments.clear()


def intimate_bind(cid, lying=False):
    """The two already share an intimate embrace (and, for the child deed,
    she lies on the bed)."""
    ie.begin_pose(conn, "embrace", [pid, cid], de.now_abs(conn),
                  main.character_locations)
    ie.set_pose_nature(pid, "intimate")
    if lying:
        who = main.fetch_characters(conn)[1]
        body = next((n for n in who if n["id"] == cid),
                    {"id": cid, "roles": []})
        main.act_engine.perform_act(conn, body, "lie",
                                    target={"id": BED, "name": "Probe Bed"},
                                    in_parley=True, source="bracket",
                                    slot="a", bind_check=False)


def chat(fake, tokens, to):
    _orig_ai = main.ai_client
    main.ai_client = fake
    try:
        return main.post_chat_turn(main.ChatRequest(
            message="Stay with me.", tokens=tokens, to_npc=to))
    except Exception as exc:
        print(f"   /api/chat raised: {exc}")
        return {}
    finally:
        main.ai_client = _orig_ai


def fade_pick(fake, finish):
    _orig_ai = main.ai_client
    main.ai_client = fake
    try:
        return main.post_parley_fade(main.FadeChoiceRequest(finish=finish))
    except Exception as exc:
        print(f"   /api/parley/fade raised: {exc}")
        return {}
    finally:
        main.ai_client = _orig_ai


def history_beats():
    return [tx for _n, tx in main.session_history
            if (tx or "").startswith("*An hour passes")]


# ===========================================================================
# 1. An accepted be_intimate under fade (the lord's offer, her reply).
# ===========================================================================
set_player_gender("Male")
reset_talk(FID)
f1 = _Fake(structured(reply="accept", speech="Yes."))
r1 = chat(f1, [{"verb": "offer", "what": "be_intimate", "target_cid": FID}],
          FID)
_ch1 = r1.get("fade_choice") or {}
check("1g. a plain intimacy asks how far first",
      _ch1.get("stage") == "how_far"
      and _ch1.get("withdraw") == "Only be intimate"
      and _ch1.get("finish") == "Lie together"
      and not r1.get("fade")
      and ("intimacy", 60) not in _advances
      and (ie.pose_of(pid) or {}).get("nature") == "intimate")
r1b = fade_pick(f1, "withdraw")
_fd1 = r1b.get("fade") or {}
print(f"   fade: {_fd1}")
check("1a. the passage rides the wire, after her words",
      _fd1.get("passage") == CANNED["passage"]
      and _fd1.get("after") == CANNED["after"]
      and _fd1.get("minutes") == 60 and _fd1.get("phase") == "after"
      and _fd1.get("nature") == "intimate")
check("1b. the clock advanced ONE HOUR through world_clock.advance "
      "(reason 'intimacy')", ("intimacy", 60) in _advances)
check("1c. her memory, through memory_gen.write_moment (the passage, about "
      "him)", len(_moments) == 1 and _moments[0][0] == FID
      and _moments[0][1] == CANNED["passage"] and _moments[0][3] == pid)
check("1d. the transcript keeps the 'an hour passes' beat with the after "
      "line", any(CANNED["after"] in b for b in history_beats()))
check("1e. the hold ended with the hour, and nothing rolled",
      ie.pose_of(pid) is None and ie.pose_of(FID) is None and not _conceive)
check("1f. the passage was asked on the background slot, one call",
      len(f1.fade_calls) == 1
      and ((f1.fade_calls[0].get("extra_body") or {}).get("id_slot")
           == main.BACKGROUND_SLOT_ID))

# ===========================================================================
# 2. lie_together, the lord as the man: the banner, then his pick.
# ===========================================================================
_full = lc.PLAYER_ACT_P
# the prompt sentence that TELLS the narrator the outcome is Opus's; the probe
# stands one in so the wiring (the decided fact reaches the call) is seen.
_fact0 = fade_scene.FADE_FINISH_FACT
fade_scene.FADE_FINISH_FACT = "FINISHFACT {man} {finish}"
player_name = rows("MATCH (c:Character {id: $p}) RETURN c.name", {"p": pid})[0][0]
_wd = lc.PLAYER_ACT_P * lc.WITHDRAW_CONCEPTION_FACTOR
for _pick, _want in (("finish", _full), ("withdraw", _wd)):
    reset_talk(FID)
    intimate_bind(FID, lying=True)
    f2 = _Fake(structured(reply="accept", speech="Come."))
    r2 = chat(f2, [{"verb": "offer", "what": "lie_together",
                    "target_cid": FID}], FID)
    _ch = r2.get("fade_choice") or {}
    check(f"2a[{_pick}]. accepted, he is the man: the fade banner, no fade "
          f"yet, no roll, the coupling held",
          _ch.get("partner_cid") == FID and _ch.get("withdraw")
          and _ch.get("finish") and not r2.get("fade") and not _conceive
          and (ie.pose_of(pid) or {}).get("nature") == "coupling"
          and ("intimacy", 60) not in _advances)
    r2b = fade_pick(f2, _pick)
    _fd2 = r2b.get("fade") or {}
    print(f"   {_pick}: rolls {[(c[0][1], c[0][2], c[0][4]) for c in _conceive]}")
    check(f"2b[{_pick}]. his pick fades it: the passage, the hour, the "
          f"hold ended",
          _fd2.get("passage") == CANNED["passage"]
          and _fd2.get("finish") == _pick
          and ("intimacy", 60) in _advances and ie.pose_of(pid) is None
          and (r2b.get("pose_broken") or {}).get("nature") == "coupling")
    check(f"2c[{_pick}]. ONE roll, player first, at "
          f"{'full' if _pick == 'finish' else 'the withdraw factor'} "
          f"(p={_want:.4f})",
          len(_conceive) == 1 and _conceive[0][0][1] == pid
          and _conceive[0][0][2] == FID
          and abs(_conceive[0][0][4] - _want) < 1e-9)
    check(f"2d[{_pick}]. the fade call was TOLD his pick as a fact, and given "
          f"no choice",
          len(f2.fade_calls) == 1
          and f"FINISHFACT {player_name} {_pick}"
          in f2.fade_calls[0]["messages"][1]["content"]
          and "decide" not in f2.fade_calls[0]["messages"][1]["content"])
# A second pick with nothing waiting is refused.
_r2c = fade_pick(_Fake(structured()), "finish")
check("2e. a pick with no hour waiting does nothing (409)", _r2c == {})

# ===========================================================================
# 3. The NPC as the man: her... his lie_together TAKEN by the lord.
# ===========================================================================
set_player_gender("Female")
reset_talk(MID)
intimate_bind(MID, lying=True)
_mname = rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": MID})[0][0]
main._pending_reach["offer"] = {"verb": "lie_together", "from_cid": MID,
                                "from_name": _mname}
# HIS OWN CHOICE: he emitted `finish: withdraw` in the turn he offered the deed
# (dialogue_actions.execute_structured keeps it); the narrator, were it to say
# otherwise, is not asked and not read.
fade_flow.note_npc_finish(MID, "withdraw", de.now_abs(conn))
f3 = _Fake(structured(speech="Rest now."),
           fade=dict(CANNED, finish="finish"))
r3 = chat(f3, [{"verb": "take", "target_cid": MID}], MID)
_fd3 = r3.get("fade") or {}
print(f"   npc man: fade {_fd3.get('finish')}, rolls "
      f"{[(c[0][1], c[0][2], c[0][4]) for c in _conceive]}")
check("3a. the take faded at once (no banner): the fade reads BEFORE the "
      "reply, and the reply came", _fd3.get("phase") == "before"
      and not r3.get("fade_choice") and bool(r3.get("turn")))
check("3b. the narrator was TOLD his own choice (withdraw), not asked for one",
      len(f3.fade_calls) == 1
      and f"FINISHFACT {_mname} withdraw"
      in f3.fade_calls[0]["messages"][1]["content"]
      and "decide 'finish' for him" not in f3.fade_calls[0]["messages"][1]["content"])
check("3c. HIS emitted WITHDRAW is honoured (the narrator's 'finish' is "
      "ignored): one roll at the reduced p",
      _fd3.get("finish") == "withdraw" and len(_conceive) == 1
      and abs(_conceive[0][0][4] - _wd) < 1e-9
      and ie.pose_of(pid) is None)
# No turn of his (the take settled it): the keyed rule answers, whatever the
# narrator says, and it is not simply always 'finish'.
reset_talk(MID)
intimate_bind(MID, lying=True)
main._pending_reach["offer"] = {"verb": "lie_together", "from_cid": MID,
                                "from_name": _mname}
_rule3 = fade_flow.finish_rule(conn, MID, pid, de.now_abs(conn))
r3b = chat(_Fake(structured(), fade=dict(CANNED, finish="withdraw")),
           [{"verb": "take", "target_cid": MID}], MID)
check("3d. with no turn of his the keyed RULE answers (narrator ignored): one "
      "roll at the rule's p",
      (r3b.get("fade") or {}).get("finish") == _rule3
      and len(_conceive) == 1
      and abs(_conceive[0][0][4] - (_wd if _rule3 == "withdraw" else _full)) < 1e-9)
_days = [fade_flow.finish_rule(conn, MID, pid, 1440 * d + 600)
         for d in range(400)]
check("3e. the rule is deterministic and no longer always 'finish' "
      "(a no-model fade can withdraw)",
      _days == [fade_flow.finish_rule(conn, MID, pid, 1440 * d + 600)
                for d in range(400)]
      and 0 < _days.count("withdraw") < len(_days))
_ow = fade_flow._wed_elsewhere
fade_flow._wed_elsewhere = lambda c, x, o: False
_w0 = [fade_flow.finish_rule(conn, MID, pid, 1440 * d + 600)
       for d in range(400)].count("withdraw")
fade_flow._wed_elsewhere = lambda c, x, o: True
_w1 = [fade_flow.finish_rule(conn, MID, pid, 1440 * d + 600)
       for d in range(400)].count("withdraw")
_oe = fade_flow._edge
fade_flow._edge = lambda c, t, x, y: t == "MARRIED_TO"
_w2 = [fade_flow.finish_rule(conn, MID, pid, 1440 * d + 600)
       for d in range(400)].count("withdraw")
fade_flow._wed_elsewhere, fade_flow._edge = _ow, _oe
print(f"   rule withdraw days of 400: not wed {_w0}, wed elsewhere {_w1}, wed to her {_w2}")
check(f"3f. wed elsewhere makes withdrawing likelier; wed to HER always finishes",
      _w1 > _w0 and _w2 == 0)
fade_flow._npc_finish.clear()
reset_talk(MID)
intimate_bind(MID, lying=True)
fade_flow.note_npc_finish(MID, "withdraw", de.now_abs(conn) - 100000)
check("3g. a stale intent of his lapses (the rule answers instead)",
      fade_flow._take_npc_finish(MID, de.now_abs(conn)) is None)

# ===========================================================================
# 4. Under `play` nothing fades.
# ===========================================================================
set_player_gender("Male")
main.write_intimacy_setting("play")
reset_talk(FID)
f4 = _Fake(structured(reply="accept"))
r4 = chat(f4, [{"verb": "offer", "what": "be_intimate", "target_cid": FID}],
          FID)
check("4. play: no fade, no banner, no hour, the intimate hold stands",
      not r4.get("fade") and not r4.get("fade_choice")
      and ("intimacy", 60) not in _advances and not f4.fade_calls
      and (ie.pose_of(pid) or {}).get("nature") == "intimate")
main.write_intimacy_setting("fade")

# ===========================================================================
# 5. A refusal never fades.
# ===========================================================================
reset_talk(FID)
f5 = _Fake(structured(reply="decline", speech="No."))
r5 = chat(f5, [{"verb": "offer", "what": "be_intimate", "target_cid": FID}],
          FID)
check("5. a refusal: no fade, no hour, no memory",
      not r5.get("fade") and not r5.get("fade_choice")
      and ("intimacy", 60) not in _advances and not _moments
      and not f5.fade_calls)

# ===========================================================================
# 6. No model: the plain line, and the hour still passes.
# ===========================================================================
reset_talk(FID)
f6 = _Fake(structured(reply="accept"), fade="the model said nothing useful")
r6 = chat(f6, [{"verb": "offer", "what": "be_intimate", "target_cid": FID}],
          FID)
_ch6 = r6.get("fade_choice") or {}
r6b = fade_pick(f6, "withdraw")
_fd6 = r6b.get("fade") or {}
check("6. no passage from the model: the plain fade line, the hour passed, "
      "the hold ended", _ch6.get("stage") == "how_far"
      and _fd6.get("plain") is True
      and "door stayed shut" in (_fd6.get("passage") or "")
      and ("intimacy", 60) in _advances and ie.pose_of(pid) is None
      and len(_moments) == 1)

# ===========================================================================
# 7. The walk-off (/api/pose).
# ===========================================================================
def _age_bind(cid, secs=100.0):
    for c in (pid, cid):
        e = ie._held_poses.get(c)
        if e:
            e["changed_real"] = time.monotonic() - secs


reset_talk(FID)
ie.begin_pose(conn, "embrace", [pid, FID], de.now_abs(conn),
              main.character_locations)
_r7a = player_api.set_player_pose(player_api.PoseBody(walked=3.0))
check("7a. a fresh bind (the client's staging walk) survives a 3 m report",
      (ie.pose_of(pid) or {}).get("verb") == "embrace"
      and not _r7a.get("pose_broken"))
_age_bind(FID)
_r7b = player_api.set_player_pose(player_api.PoseBody(walked=1.0))
check("7b. a short step (1 m) ends nothing",
      (ie.pose_of(pid) or {}).get("verb") == "embrace")
_r7c = player_api.set_player_pose(player_api.PoseBody(walked=3.0))
check("7c. walking 3 m away ends the hold, with its deed line",
      ie.pose_of(pid) is None and ie.pose_of(FID) is None
      and (_r7c.get("pose_broken") or {}).get("verb") == "embrace"
      and bool(_r7c.get("deeds")))
reset_talk(FID)
ie.begin_pose(conn, "embrace", [pid, FID], de.now_abs(conn),
              main.character_locations)
ie.set_pose_nature(pid, "coupling")
_age_bind(FID)
_r7d = player_api.set_player_pose(player_api.PoseBody(walked=4.0))
check("7d. a coupling walked off is BROKEN: the hold ends, nothing rolls",
      ie.pose_of(pid) is None and not _conceive
      and (_r7d.get("pose_broken") or {}).get("nature") == "coupling")

# ===========================================================================
# 8. THE CHILD DEED'S GATE (handshake.lie_together_open, the one door).
#    Under fade an accepted be_intimate ENDS the hold, so the child deed is
#    open inside ANY hold the pair share; under play only an intimate one;
#    never with no hold at all.
# ===========================================================================
from db import deed_menu             # noqa: E402
from db import handshake as hs       # noqa: E402


def tender_bind(cid, lying=False):
    """The two share a TENDER embrace (and, `lying`, BOTH lie on the probe
    bed: she on :a, he on :b)."""
    # The faded hours above ran the clock into the night: a soul of the room
    # may have gone to sleep in the probe bed, and another may walk in to
    # take a free place mid-turn — so clear it, and leave no place free.
    for _occ, _s in pose_book.occupants(conn, ROOM, de.now_abs(conn)).get(
            BED, ()):
        pose_book.release(conn, _occ)
    ie.begin_pose(conn, "embrace", [pid, cid], de.now_abs(conn),
                  main.character_locations)
    if lying:
        _pl, who = main.fetch_characters(conn)
        body = next((n for n in who if n["id"] == cid),
                    {"id": cid, "roles": []})
        for _b, _slot in ((body, "a"), (_pl, "b")):
            main.act_engine.perform_act(conn, _b, "lie",
                                        target={"id": BED,
                                                "name": "Probe Bed"},
                                        in_parley=True, source="bracket",
                                        slot=_slot, bind_check=False)


def _menu_of(cid, mode):
    _pl, _npcs = main.fetch_characters(conn)
    _all = [_pl] + list(_npcs)
    body = next(n for n in _all if n["id"] == cid)
    return deed_menu.build_deed_menu(conn, body, _all, None,
                                     locations=main.character_locations,
                                     intimacy_mode=mode)


def _offer_enum(menu):
    v = next(a for a in deed_menu.act_variants(menu)
             if a["properties"]["verb"].get("const") == "offer")
    return v["properties"]["what"]["enum"]


def _pair_open():
    _room = main.get_room_details()
    return (((_room or {}).get("player") or {}).get("pair")
            or {}).get("lie_together_open")


_player_body = main.fetch_characters(conn)[0]
_f_body = next(n for n in main.fetch_characters(conn)[1] if n["id"] == FID)
set_player_gender("Male")

# (a) fade, a tender embrace: offered, the pair payload says so, and the
# lord's chip is taken into a COUPLING (and, he being the man, the banner;
# his pick fades it).
main.write_intimacy_setting("fade")
reset_talk(FID)
tender_bind(FID, lying=True)
_mf = _menu_of(FID, "fade")
_mlive = _menu_of(FID, None)
check("8a1. fade + a tender embrace: the gate is open; her offer enum "
      "carries lie_together (and a mode-less menu reads the live setting)",
      (ie.pose_of(pid) or {}).get("nature") == "tender"
      and hs.lie_together_open_between(pid, FID, "fade")
      and _mf.get("lie_together_open") is True
      and "intercourse" in _offer_enum(_mf)
      and _mlive.get("lie_together_open") is True)
check("8d1. fade + a tender embrace: /api/room's pair.lie_together_open is "
      "true", _pair_open() is True)
f8 = _Fake(structured(reply="accept", speech="Come."))
r8 = chat(f8, [{"verb": "offer", "what": "lie_together", "target_cid": FID}],
          FID)
_ch8 = r8.get("fade_choice") or {}
check("8a2. fade: his lie_together from a TENDER hold is taken into a "
      "coupling (the banner, no roll yet)",
      (ie.pose_of(pid) or {}).get("nature") == "coupling"
      and _ch8.get("partner_cid") == FID and not _conceive
      and not any("not so close" in (tx or "")
                  for _n, tx in main.session_history))
r8b = fade_pick(f8, "finish")
check("8a3. ...and his pick fades it: the passage, the hour, the hold ended",
      (r8b.get("fade") or {}).get("passage") == CANNED["passage"]
      and ("intimacy", 60) in _advances and ie.pose_of(pid) is None
      and len(_conceive) == 1)
# Her offer at him from a tender hold (parley_turn's pre-gate): his chip.
reset_talk(FID)
tender_bind(FID)
# The model's word for the child deed is `intercourse` (contact_engine.
# MODEL_WHAT_NAMES, 11-07); under the verb fence `lie_together` from the model
# is refused (user 11-11: it reads as lying down).
chat(_Fake(structured(acts=[{"verb": "offer", "target": "c0",
                             "what": "intercourse"}], speech="Stay.")),
     [], FID)
check("8a4. fade: HER lie_together at him from a tender hold becomes his "
      "chip to answer (not refused)",
      ((main._pending_reach.get("offer") or {}).get("verb")
       == "lie_together"))
# ...but the model writing the INTERNAL name is refused, never read as
# intercourse (user 11-11: lie_together reads as lying down).
reset_talk(FID)
tender_bind(FID)
chat(_Fake(structured(acts=[{"verb": "offer", "target": "c0",
                             "what": "lie_together"}], speech="Stay.")),
     [], FID)
check("8a4b. fade: a model act spelled lie_together is refused (no offer to "
      "answer)", not main._pending_reach.get("offer"))
# The settle itself, both modes, straight (the refusal line on a no).
reset_talk(FID)
tender_bind(FID, lying=True)
_s8f = hs.settle(conn, "lie_together", _player_body, _f_body, True,
                 de.now_abs(conn), locations=main.character_locations,
                 player_id=pid, rolled=main.bed_rolled_with,
                 intimacy_mode="fade")
check("8a5. the settle (fade, tender): done, a coupling, no roll",
      _s8f.get("done") and (ie.pose_of(pid) or {}).get("nature")
      == "coupling" and not _conceive)

# (b) play, a tender embrace: not offered, the chip refused, the settle
# refused `not_intimate` — exactly as before.
main.write_intimacy_setting("play")
reset_talk(FID)
tender_bind(FID, lying=True)
_mp = _menu_of(FID, "play")
_mplive = _menu_of(FID, None)
check("8b1. play + a tender embrace: the gate is shut; lie_together is NOT "
      "in her offer enum (and the live setting agrees)",
      not hs.lie_together_open_between(pid, FID, "play")
      and _mp.get("lie_together_open") is False
      and "intercourse" not in _offer_enum(_mp)
      and "intercourse" not in _offer_enum(_mplive))
check("8d2. play + a tender embrace: pair.lie_together_open is false",
      _pair_open() is False)
_s8p = hs.settle(conn, "lie_together", _player_body, _f_body, True,
                 de.now_abs(conn), locations=main.character_locations,
                 player_id=pid, rolled=main.bed_rolled_with,
                 intimacy_mode="play")
check("8b2. the settle (play, tender): refused with the not_intimate line; "
      "the hold stays tender",
      not _s8p.get("done")
      and "not so close" in (_s8p.get("line") or "")
      and (ie.pose_of(pid) or {}).get("nature") == "tender")
_out8 = {}
_b8, _e8, _a8, _r8, _p8, _v8, _l8 = main._execute_player_tokens(
    conn, _player_body, [_f_body],
    [{"verb": "offer", "what": "lie_together", "target_cid": FID}],
    de.now_abs(conn), out=_out8)
check("8b3. play: his chip from a tender hold is refused before she is "
      "asked (no reach, an impossible verdict)",
      _r8 is None and any(v.get("outcome") == "impossible" for v in _v8))
# ...and an intimate hold under play still opens it (today's rule).
ie.set_pose_nature(pid, "intimate")
_mpi = _menu_of(FID, "play")
check("8b4. play + an INTIMATE hold: open (offer enum, pair payload)",
      "intercourse" in _offer_enum(_mpi) and _pair_open() is True)

# (c) no shared hold at all: shut in both modes.
for _mode in ("fade", "play"):
    main.write_intimacy_setting(_mode)
    reset_talk(FID)
    _mn = _menu_of(FID, _mode)
    _sn = hs.settle(conn, "lie_together", _player_body, _f_body, True,
                    de.now_abs(conn), locations=main.character_locations,
                    player_id=pid, rolled=main.bed_rolled_with,
                    intimacy_mode=_mode)
    check(f"8c[{_mode}]. no hold shared: not offered, no pair, the settle "
          f"refused not_intimate",
          not hs.lie_together_open_between(pid, FID, _mode)
          and "intercourse" not in _offer_enum(_mn)
          and not _sn.get("done") and "not so close" in (_sn.get("line") or "")
          and ie.pose_of(pid) is None and _pair_open() is None)
main.write_intimacy_setting("fade")
reset_talk(FID)

# ===========================================================================
# 9. The how_far banner: answer "finish" (lie together).
# ===========================================================================
from db import contact_engine        # noqa: E402

set_player_gender("Male")
_orig_consent = contact_engine.consent_mechanical


def _no_roll(*a, **kw):
    raise AssertionError("consent_mechanical was asked: the lord's Lie "
                         "together is answered in her own turn now")


contact_engine.consent_mechanical = _no_roll
try:
    # (a) She accepts in her own turn: the hold becomes a coupling.
    reset_talk(FID)
    for _occ, _s in pose_book.occupants(conn, ROOM, de.now_abs(conn)).get(
            BED, ()):
        pose_book.release(conn, _occ)
    f9a = _Fake(structured(reply="accept", speech="Come."))
    r9a = chat(f9a, [{"verb": "offer", "what": "be_intimate",
                      "target_cid": FID}], FID)
    _ch9a = r9a.get("fade_choice") or {}
    r9a_pick = fade_pick(f9a, "finish")
    check("9a. Lie together asks HER (fade_ask), nothing faded, no roll",
          (r9a_pick.get("fade_ask") or {}).get("target_cid") == FID
          and not r9a_pick.get("fade")
          and ("intimacy", 60) not in _advances
          and (ie.pose_of(pid) or {}).get("nature") == "intimate")
    r9a_ans = chat(f9a, [{"verb": "offer", "what": "lie_together",
                          "target_cid": FID}], FID)
    _ch9a_fin = r9a_ans.get("fade_choice") or {}
    check("9a2. she accepts in her turn: a coupling and the 'finish' banner",
          (ie.pose_of(pid) or {}).get("nature") == "coupling"
          and _ch9a_fin.get("stage") == "finish"
          and ("intimacy", 60) not in _advances and not _conceive)
    r9a_fade = fade_pick(f9a, "finish")
    _fd9a = r9a_fade.get("fade") or {}
    check("9b. finish banner answered: fade ran once as a coupling",
          _fd9a.get("nature") == "coupling"
          and _fd9a.get("finish") == "finish"
          and ("intimacy", 60) in _advances
          and ie.pose_of(pid) is None
          and len(_conceive) == 1)

    # (b) She declines in her own turn.
    reset_talk(FID)
    f9b = _Fake(structured(reply="decline", speech="Not that."))
    intimate_bind(FID, lying=True)
    fade_flow._pending[pid] = {"partner": FID, "stage": "how_far"}
    r9b_pick = fade_pick(f9b, "finish")
    r9b_ans = chat(f9b, [{"verb": "offer", "what": "lie_together",
                          "target_cid": FID}], FID)
    _fd9b = r9b_ans.get("fade") or {}
    # THIS pair's DEED rolls only: the faded hour may cross a game day, and
    # the realm's daily pass (salt "conceive|<day>") then calls the spy for
    # every couple - this one too now that lovers are in it (2026-10-07),
    # where attempt_conception refuses the lord's own bed (allow_player).
    _pair9 = {pid, FID}
    _ours9 = [c for c in _conceive
              if {c[0][1], c[0][2]} & _pair9 == _pair9
              and not str(c[0][5]).startswith("conceive|")]
    check("9c. declined in her turn: faded as only intimate with declined == "
          "'lie_together'",
          (r9b_pick.get("fade_ask") or {}).get("target_cid") == FID
          and _fd9b.get("nature") == "intimate"
          and _fd9b.get("declined") == "lie_together"
          and ("intimacy", 60) in _advances
          and ie.pose_of(pid) is None
          and not _ours9)
finally:
    contact_engine.consent_mechanical = _orig_consent

# ===========================================================================
# 10. THE NPC MAN'S OWN `finish` (marriage-under-strain P2): the key exists in
#     his grammar only under fade, for a man-woman pair with the lord, with an
#     intimacy deed pending from her or a hold shared; his emission is kept
#     only in the turn he offers / accepts the deed.
# ===========================================================================
import dialogue_actions  # noqa: E402


def _menu10(cid, mode, offer=None):
    _pl, _npcs = main.fetch_characters(conn)
    _all = [_pl] + list(_npcs)
    body = next(n for n in _all if n["id"] == cid)
    return body, deed_menu.build_deed_menu(
        conn, body, _all, None, locations=main.character_locations,
        intimacy_mode=mode, offer=offer)


def _has_finish(menu):
    sch = deed_menu.turn_schema(menu)
    return "finish" in sch["properties"], sch


main.write_intimacy_setting("fade")
set_player_gender("Female")
reset_talk(MID)
tender_bind(MID)
_body10, _m10 = _menu10(MID, "fade")
_has, _sch10 = _has_finish(_m10)
check("10a. fade, he the man, a hold shared with the lady: his grammar carries "
      "a nullable top-level `finish` (withdraw | finish) after `mood`",
      _has and _m10.get("fade_finish_open") is True
      and "null" in json.dumps(_sch10["properties"]["finish"])
      and "withdraw" in json.dumps(_sch10["properties"]["finish"])
      and list(_sch10["properties"]).index("finish")
      > list(_sch10["properties"]).index("mood"))
check("10b. under `play` the key is not there",
      not _has_finish(_menu10(MID, "play")[1])[0])
set_player_gender("Male")
check("10c. a man-man pair never has it",
      not _has_finish(_menu10(MID, "fade")[1])[0])
set_player_gender("Female")
reset_talk(MID)
check("10d. no hold and no deed pending: not there",
      not _has_finish(_menu10(MID, "fade")[1])[0])
_off10 = {"from": pid, "what": "be_intimate"}
_body10, _m10p = _menu10(MID, "fade", offer=_off10)
check("10e. a be_intimate pending from her opens it with no hold",
      _has_finish(_m10p)[0])
set_player_gender("Male")
_bodyF, _mF = _menu10(FID, "fade", offer=_off10)
check("10f. the woman of the pair is never given the key",
      not _has_finish(_mF)[0])
set_player_gender("Female")

# execute_structured keeps it ONLY in a turn that accepts / offers the deed
fade_flow._npc_finish.clear()
dialogue_actions.execute_structured(
    conn, _body10, {"thought": "t", "reply_to_offer": "accept", "acts": [],
                    "finish": "withdraw"}, _m10p)
check("10g. accepting her be_intimate with `finish: withdraw` keeps his choice",
      (fade_flow._npc_finish.get(MID) or (None,))[0] == "withdraw")
fade_flow._npc_finish.clear()
dialogue_actions.execute_structured(
    conn, _body10, {"thought": "t", "reply_to_offer": "decline", "acts": [],
                    "finish": "withdraw"}, _m10p)
check("10h. declining keeps nothing", not fade_flow._npc_finish)
tender_bind(MID)
_body10b, _m10b = _menu10(MID, "fade")
dialogue_actions.execute_structured(
    conn, _body10b, {"thought": "t", "acts": [], "finish": "finish"}, _m10b)
check("10i. a `finish` in a turn that offers nothing is not kept",
      not fade_flow._npc_finish)
_alias_pl = deed_menu.alias_for(_m10b, pid)
dialogue_actions.execute_structured(
    conn, _body10b, {"thought": "t", "finish": "finish", "acts": [
        {"verb": "offer", "target": _alias_pl, "what": "be_intimate"}]},
    _m10b)
check("10j. ...but with his own offer of the deed in the same turn it is",
      (fade_flow._npc_finish.get(MID) or (None,))[0] == "finish")
fade_flow._npc_finish.clear()
ie.clear_held_poses()

# ===========================================================================
# 11. FADE TO BLACK ON REQUEST (user 2026-11-07): under `play`, the strip's
#     button skips a played-out hold ahead (/api/parley/fade_now).
# ===========================================================================
def fade_now(fake):
    _orig_ai = main.ai_client
    main.ai_client = fake
    try:
        return main.post_parley_fade_now()
    except main.HTTPException as exc:
        return {"status": exc.status_code}
    finally:
        main.ai_client = _orig_ai


set_player_gender("Male")
main.write_intimacy_setting("play")
reset_talk(FID)
check("11a. no intimate hold: fade_now refuses (409)",
      fade_now(_Fake(structured())) == {"status": 409})
tender_bind(FID)
check("11b. a TENDER hold is not faded on request (409)",
      fade_now(_Fake(structured())) == {"status": 409}
      and ie.pose_of(pid) is not None)
reset_talk(FID)
f11 = _Fake(structured(reply="accept"))
chat(f11, [{"verb": "offer", "what": "be_intimate", "target_cid": FID}], FID)
_held11 = (ie.pose_of(pid) or {}).get("nature") == "intimate"
r11a = fade_now(f11)
check("11c. an intimate hold (a man and a woman) asks how far first, as the "
      "setting does; nothing faded yet",
      _held11 and (r11a.get("fade_choice") or {}).get("stage") == "how_far"
      and not r11a.get("fade") and ("intimacy", 60) not in _advances
      and (ie.pose_of(pid) or {}).get("nature") == "intimate")
r11 = fade_pick(f11, "withdraw")
# The faded hour runs the world's clock: other couples of the realm may roll
# in it, so only a roll naming the lord counts here.
_mine11 = [c for c in _conceive if pid in (c[0][1], c[0][2])]
check("11c2. 'Only be intimate' fades it: the passage, ONE hour, the hold "
      "ended, no roll of his",
      (r11.get("fade") or {}).get("passage") == CANNED["passage"]
      and ("intimacy", 60) in _advances
      and ie.pose_of(pid) is None and not _mine11
      and len(f11.fade_calls) == 1)
# 'Lie together' from the button's banner: she consents in her own turn, it
# becomes a coupling, and he - the man - is asked how it ends.
reset_talk(FID)
intimate_bind(FID, lying=True)
f11u = _Fake(structured(reply="accept"))
r11u = fade_now(f11u)
r11u_ask = fade_pick(f11u, "finish")
r11u2 = chat(f11u, [{"verb": "offer", "what": "lie_together",
                     "target_cid": FID}], FID)
check("11c3. 'Lie together' from the button: a coupling, then his "
      "Withdraw/Finish banner",
      (r11u.get("fade_choice") or {}).get("stage") == "how_far"
      and (r11u_ask.get("fade_ask") or {}).get("target_cid") == FID
      and (r11u2.get("fade_choice") or {}).get("stage") == "finish"
      and (ie.pose_of(pid) or {}).get("nature") == "coupling")
fade_pick(f11u, "finish")
# Two of one sex: be_intimate is their full act - no question, it fades.
reset_talk(MID)
intimate_bind(MID)
f11s = _Fake(structured())
r11s = fade_now(f11s)
check("11f. two men in an intimate hold: no 'how far' banner (no lie "
      "together for them), it fades as it stands",
      not r11s.get("fade_choice")
      and (r11s.get("fade") or {}).get("passage") == CANNED["passage"]
      and ie.pose_of(pid) is None)
reset_talk(FID)
intimate_bind(FID, lying=True)
f11b = _Fake(structured(reply="accept", speech="Come."))
chat(f11b, [{"verb": "offer", "what": "lie_together", "target_cid": FID}], FID)
_coup11 = (ie.pose_of(pid) or {}).get("nature") == "coupling"
r11b = fade_now(f11b)
check("11d. a coupling whose man is the lord: the banner first, nothing "
      "faded yet",
      _coup11 and (r11b.get("fade_choice") or {}).get("partner_cid") == FID
      and not r11b.get("fade") and ("intimacy", 60) not in _advances
      and (ie.pose_of(pid) or {}).get("nature") == "coupling")
r11c = fade_pick(f11b, "withdraw")
check("11e. ...and his pick fades it with ONE roll at the withdraw factor",
      (r11c.get("fade") or {}).get("finish") == "withdraw"
      and ie.pose_of(pid) is None
      and [round(c[0][4], 9) for c in _conceive
           if pid in (c[0][1], c[0][2])] == [round(_wd, 9)])
main.write_intimacy_setting("fade")
ie.clear_held_poses()

# ===========================================================================
# 12. THE BANNER'S LIE TOGETHER IS ANSWERED IN HER OWN TURN (user 11-08):
#     choose() asks (never rolls consent); settle_ask fades a coupling on a
#     yes (also under `play`), a warm intimate hour on a no; a stale or
#     other-partner ask is dropped; the talk reaches the prompt, masked.
# ===========================================================================
from db import contact_engine as _ce12   # noqa: E402

_orig_cm12 = _ce12.consent_mechanical


def _boom12(*a, **kw):
    raise AssertionError("consent_mechanical rolled")


_ce12.consent_mechanical = _boom12
set_player_gender("Male")
_player12 = main.fetch_characters(conn)[0]
try:
    main.write_intimacy_setting("fade")
    reset_talk(FID)
    intimate_bind(FID, lying=True)
    fade_flow._pending[pid] = {"partner": FID, "stage": "how_far"}
    r12a = fade_flow.choose(main, conn, _Fake(structured()), _player12,
                            "finish")
    check("12a. choose(how_far, finish) returns the ask and sets stage "
          "asking; no consent roll, no fade",
          (r12a or {}).get("ask", {}).get("target_cid") == FID
          and r12a["ask"]["what"] == "lie_together"
          and (fade_flow._pending.get(pid) or {}).get("stage") == "asking"
          and ("intimacy", 60) not in _advances)

    # (b) accepted under PLAY: forced, so it fades (the player asked for it).
    # The reach settled the hold a coupling first, so the lord (the man) is
    # asked how it ends.
    main.write_intimacy_setting("play")
    reset_talk(FID)
    intimate_bind(FID, lying=True)
    ie.set_pose_nature(pid, "coupling")
    fade_flow._pending[pid] = {"partner": FID, "stage": "asking",
                               "at": de.now_abs(conn)}
    r12b = fade_flow.settle_ask(main, conn, _Fake(structured()), _player12,
                                FID, "lie_together", "accepted")
    check("12b. accepted under `play` is acted on (the finish banner), "
          "the ask is gone",
          bool(r12b) and bool(r12b.get("choice") or r12b.get("fade"))
          and fade_flow.asking_for(pid) is None)
    reset_talk(FID)
    intimate_bind(FID, lying=True)
    check("12b2. on_accepted without force under `play` fades nothing",
          fade_flow.on_accepted(main, conn, _Fake(structured()), _player12,
                                FID, "lie_together") is None)

    # (c) refused -> declined fade, declined_by + the masked talk in the prompt.
    main.write_intimacy_setting("fade")
    reset_talk(FID)
    intimate_bind(FID, lying=True)
    _real12 = next(n["name"] for n in main.fetch_characters(conn)[1]
                   if n["id"] == FID)
    main.session_history = [("Lord", f"Come here, {_real12}."),
                            (_real12, "The bed is right there."),
                            ("Narrator", f"*{_real12} smiles.*")]
    _orig_mask12 = main.masked_turn_name
    main.masked_turn_name = lambda p, c, n, roles=None: (
        "the maid" if c == FID else n)
    fade_flow._pending[pid] = {"partner": FID, "stage": "asking",
                               "at": de.now_abs(conn)}
    f12c = _Fake(structured())
    try:
        r12c = fade_flow.settle_ask(main, conn, f12c, _player12, FID,
                                    "lie_together", "refused")
    finally:
        main.masked_turn_name = _orig_mask12
    _p12 = (f12c.fade_calls[0]["messages"][1]["content"]
            if f12c.fade_calls else "")
    check("12c. refused: an intimate hour faded, declined == lie_together, "
          "the prompt told she would not",
          bool(r12c) and (r12c.get("fade") or {}).get("nature") == "intimate"
          and r12c["fade"].get("declined") == "lie_together"
          and "WOULD NOT HAVE INTERCOURSE" in _p12
          and "the maid WOULD NOT" in _p12 and ie.pose_of(pid) is None)
    check("12d. the talk reaches the prompt with her name masked",
          "THE TALK BEFORE THE HOUR" in _p12
          and "the maid: The bed is right there." in _p12
          and _real12 not in _p12.split("THE TALK BEFORE THE HOUR")[1])

    # (e) a stale ask, and another partner's, are dropped and never acted on.
    reset_talk(FID)
    intimate_bind(FID, lying=True)
    fade_flow._pending[pid] = {"partner": FID, "stage": "asking",
                               "at": de.now_abs(conn) - 31}
    r12e = fade_flow.settle_ask(main, conn, _Fake(structured()), _player12,
                                FID, "lie_together", "accepted")
    fade_flow._pending[pid] = {"partner": FID, "stage": "asking",
                               "at": de.now_abs(conn)}
    r12e2 = fade_flow.settle_ask(main, conn, _Fake(structured()), _player12,
                                 MID, "lie_together", "accepted")
    check("12e. a stale ask and another partner's are dropped (None, "
          "pending gone, hold untouched, no hour)",
          r12e is None and r12e2 is None and fade_flow.asking_for(pid) is None
          and ("intimacy", 60) not in _advances
          and (ie.pose_of(pid) or {}).get("nature") == "intimate")

    # (f) end to end: the refusal beat in the transcript is the warm one.
    reset_talk(FID)
    intimate_bind(FID, lying=True)
    fade_flow._pending[pid] = {"partner": FID, "stage": "asking",
                               "at": de.now_abs(conn)}
    f12f = _Fake(structured(reply="decline", speech="Not that, love."))
    r12f = chat(f12f, [{"verb": "offer", "what": "lie_together",
                        "target_cid": FID}], FID)
    _hist12 = " ".join(tx for _n, tx in main.session_history)
    _wit12 = " ".join(tx for _n, tx in main.witnessed_history.get(FID, []))
    check("12f. a refusal in her turn: the warm beat in the transcript "
          "(not 'will not'), the hour faded as intimate",
          "keeps the hour short of intercourse" in _hist12
          and "will not" not in _hist12
          and (r12f.get("fade") or {}).get("declined") == "lie_together")
    print("   12f witnessed:", _wit12[:200])

    # (g) a turn that never carried the offer drops the ask.
    reset_talk(FID)
    intimate_bind(FID, lying=True)
    fade_flow._pending[pid] = {"partner": FID, "stage": "asking",
                               "at": de.now_abs(conn)}
    r12g = chat(_Fake(structured(speech="Hm.")), [], FID)
    check("12g. an ordinary line while an ask waits drops it, no fade",
          not r12g.get("fade") and fade_flow.asking_for(pid) is None
          and ("intimacy", 60) not in _advances)

    # (h) L452/L1676/L1677: the ask got no answer of hers (a lull, a settle,
    # a turn to a third soul): the warm hour fades WITH the warm beat.
    reset_talk(FID)
    intimate_bind(FID, lying=True)
    main.session_history = []
    fade_flow._pending[pid] = {"partner": FID, "stage": "asking",
                               "at": de.now_abs(conn)}
    r12h = main._fade_ask_unheard(
        _player12, _Fake(structured()),
        [{"verb": "offer", "what": "lie_together", "target_cid": FID}])
    _hist12h = " ".join(tx for _n, tx in main.session_history)
    _ix12h = [i for i, (_n, tx) in enumerate(main.session_history)
              if "keeps the hour short of intercourse" in tx]
    _nx12h = [i for i, (_n, tx) in enumerate(main.session_history)
              if _n == "Narrator"]
    check("12h. an unanswered ask fades the declined hour with the warm beat",
          bool(r12h) and (r12h.get("fade") or {}).get("declined") == "lie_together"
          and "keeps the hour short of intercourse" in _hist12h
          and fade_flow.asking_for(pid) is None)
    check("12h'. the warm beat comes BEFORE the hour's aftermath line",
          len(_ix12h) == 1 and bool(_nx12h) and _ix12h[0] < _nx12h[-1])
    print("   12h:", str(r12h)[:120], "|", _hist12h[:120])
finally:
    _ce12.consent_mechanical = _orig_cm12
main.write_intimacy_setting("fade")
ie.clear_held_poses()

fade_scene.FADE_FINISH_FACT = _fact0
# ---------------------------------------------------------------------------
set_player_gender(_pgender0)
world_clock.advance = _orig_adv
memory_gen.write_moment = _orig_moment
ie.clear_held_poses()
try:
    os.remove(main.MACHINE_SETTINGS_FILE)
except Exception:
    pass

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
