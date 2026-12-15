"""
Handshake probe — a deed of two bodies, offered and answered in turn
(deed channel A2).

docs/deed_channel_contract.md is the law; the user's decisions of 2026-09-27
bind. What this pins:

  1. A player `embrace` offer: the target's schema carries a REQUIRED
     `reply_to_offer`; accept binds both; decline leaves no bind and a
     declined deed line.
  2. A `hug` plays and releases itself: no bind after the turn.
  3. `lie_beside` puts the player on the FREE place (`:b`) of the bed the
     target lies on (`:a`), lying, bound to her.
  4. INTIMACY IS A LAYER (2026-09-27): `be_intimate` begins an intimate
     embrace (or flags the pair's bind), clears Frustrated and fills love
     ONCE per pair per talk, and never rolls; `lie_together` (the child
     deed; `lie_with` its alias) is refused outside an intimate bind, lays
     them on one bed as a COUPLING, and the roll waits for its END (a
     finish — the man's choice) — once per partner per talk.
  5. The bed referee does not run in a player's talk.
  6. An NPC's offer at the player -> `contact_offer` -> the player's `take`
     binds; `decline` binds nothing.
  7. The player's `let_go` ends his bind; an NPC's `let_go` act ends hers.
  8. No consent_mechanical call and no extra LLM call in the player's path
     (the client's calls are counted).
  9. The `deeds` payload carries done / declined lines — on the turn, and on
     /api/chat's wire, names masked.
 10. The vocabularies agree (grammar, executor, contact tables); an NPC's
     offer at a MEMBER waits for that member's own turn; /api/contact
     refuses a handshake verb with the offer token to send instead.

The LLM is a fake that captures each request and returns canned structured
turns. Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe handshake_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn     # noqa: E402
import dialogue_actions as dax  # noqa: E402
from fastapi import HTTPException    # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import deed_menu, pose_book  # noqa: E402
from db import contact_engine as ce  # noqa: E402
from db import handshake as hs       # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import verb_law as vl        # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402
from db import needs as needs_mod    # noqa: E402
from db.ages import is_infant, ROMANCE_MIN        # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=None):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + ("" if cond or detail is None else f"  {detail!r}"))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# ---------------------------------------------------------------------------
# The stage: the player's keep room, two grown souls, a two-place bed.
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
        # the romance floor (14c163ef: 18 everywhere): a pair this probe asks
        # for intimacy must be old enough for it, or the minor fence refuses
        _yrs = _today.year - dob.year - ((_today.month, _today.day) < (dob.month, dob.day))
        return not is_infant(_yrs) and _yrs >= ROMANCE_MIN
    except Exception:
        return False


_pg = rows("MATCH (c:Character {id: $p}) RETURN c.gender", {"p": pid})
PLAYER_GENDER = (_pg[0][0] if _pg else "") or ""
_grown_all = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob, c.gender ORDER BY c.id")
    if _grown(r[2])]
# A first: a soul of the OTHER sex to the lord, so the coupling's roll (the
# child deed, section 4) can be reached at all.
_opp = [r for r in _grown_all if (r[3] or "") in ("Male", "Female")
        and (r[3] or "") != PLAYER_GENDER]
_rest = [r for r in _grown_all if not _opp or r[0] != _opp[0][0]]
souls = ([_opp[0]] if _opp else []) + _rest
souls = souls[:3]
A, B, C = (s[0] for s in souls)
for _cid in (A, B, C):
    move_engine._write_both(_cid, ROOM)
for _cid in (A, B, C, pid):
    pose_book.release(conn, _cid)

BED = "loc_handshakeprobe_bed"
probe_fixtures.create_cypher(conn,
    "CREATE (a:LocationNode {id: $id, name: 'Probe Bed', type: 'AssetPoint', "
    "x: 0.0, y: 0.0, elevation: 0.0, local_x: 1.0, local_y: 0.0, "
    "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
    {"id": BED, "b": json.dumps({"yaw": 0.0})})
conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
             "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": BED})

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid, i):
    return by_id.get(cid) or {"id": cid, "name": souls[i][1], "roles": [],
                              "role_desc": "someone"}


npcA, npcB, npcC = _npc(A, 0), _npc(B, 1), _npc(C, 2)
NPCS = [npcA, npcB, npcC]
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS


# ---------------------------------------------------------------------------
# The fake LLM: counts every call, answers each from a queue of canned turns.
# ---------------------------------------------------------------------------
class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Fake:
    def __init__(self, *replies):
        self.calls = []
        self.replies = list(replies)
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = (outer.replies.pop(0) if len(outer.replies) > 1
                     else outer.replies[0])
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()

    def schemas(self):
        """The structured TURN calls' schemas (a soul's first turn may also
        write her sheet through a json_object call first)."""
        return [((c.get("response_format") or {}).get("json_schema") or {})
                .get("schema") or {} for c in self.calls
                if (c.get("response_format") or {}).get("type")
                == "json_schema"]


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


# Spies: the checker and the bed referee must never be reached in the
# player's path.
_cm_calls = []
_orig_cm = ce.consent_mechanical


def _spy_cm(*a, **kw):
    _cm_calls.append(a)
    return _orig_cm(*a, **kw)


ce.consent_mechanical = _spy_cm
_referee_calls = []
# The bed referee is GONE (2026-10-06): the spy stays, so the "no referee was
# consulted" checks below still hold if anything ever brings one back.
_orig_ref = getattr(main, "classify_consummation", None)


def _spy_ref(*a, **kw):
    _referee_calls.append(a)
    return {"act": "penetrative"}


main.classify_consummation = _spy_ref

_conceive = []
_orig_ac = lc.attempt_conception


def _spy_ac(*a, **kw):
    _conceive.append((a, kw))
    return None


lc.attempt_conception = _spy_ac


def reset_talk(members=(A,)):
    ie.clear_held_poses()
    for _c in (A, B, C):
        ie._notes.pop(_c, None)
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [(player["name"], "Come here.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None


def player_reach(verb, target=npcA):
    return {"verb": verb, "target_cid": target["id"],
            "target_name": target["name"], "actor_cid": pid,
            "actor_name": player["name"]}


def turn(fake, winner=npcA, reach=None, source="Come here."):
    return parley_turn.resolve_turn(
        main, conn, fake, player, NPCS, NPC_DICT, ALL, winner,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text=source, trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe", reach=reach)


def styles(t):
    return [(d.get("style"), d.get("who")) for d in (t or {}).get("deeds") or []]


# ===========================================================================
# 10. The vocabularies agree.
# ===========================================================================
check("10. grammar, executor and contact tables name the same handshakes",
      tuple(deed_menu.OFFER_WHATS) == tuple(ce.HANDSHAKE_WHATS)
      and set(dax._OFFER_WHATS) == set(ce.HANDSHAKE_WHATS))

# ===========================================================================
# 1. A player embrace offer: required reply; accept binds; decline does not.
# ===========================================================================
reset_talk()
f1 = _Fake(structured(reply="accept", speech="Gladly."))
t1 = turn(f1, reach=player_reach("embrace"))
sch = (f1.schemas() or [{}])[0]
check("1a. the target's schema carries reply_to_offer, REQUIRED",
      "reply_to_offer" in (sch.get("properties") or {})
      and "reply_to_offer" in (sch.get("required") or []))
check("1b. accept binds both in a lasting embrace",
      (ie.pose_of(A) or {}).get("verb") == "embrace"
      and pid in (ie.pose_of(A) or {}).get("partners", [])
      and (ie.pose_of(pid) or {}).get("verb") == "embrace")
check("1c. ...the wire says so (pose_engaged lasting, verdict accepted)",
      (t1.get("pose_engaged") or {}).get("lasting") is True
      and (t1.get("reach_verdict") or {}).get("outcome") == "accepted")
check("1d. ...and one done deed line",
      ("done", pid) in styles(t1))

reset_talk()
f1b = _Fake(structured(reply="decline", speech="Not now."))
t1b = turn(f1b, reach=player_reach("embrace"))
check("1e. decline leaves no bind", ie.pose_of(A) is None
      and ie.pose_of(pid) is None)
check("1f. ...and a declined deed line, the refuser's",
      ("declined", A) in styles(t1b)
      and (t1b.get("reach_verdict") or {}).get("outcome") == "refused")
check("1g. ...which the transcript carries too",
      any("steps back" in (tx or "") for _n, tx in main.session_history))

# A turn with NO reply (the json_object fallback that says nothing) declines.
reset_talk()
f1c = _Fake(json.dumps({"thought": "t", "speech": "Hm.", "action": ""}))
t1c = turn(f1c, reach=player_reach("embrace"))
check("1h. no reply at all is a decline (no checker asked)",
      ie.pose_of(A) is None
      and (t1c.get("reach_verdict") or {}).get("outcome") == "refused")

# ===========================================================================
# 2. A hug plays and releases itself.
# ===========================================================================
reset_talk()
t2 = turn(_Fake(structured(reply="accept")), reach=player_reach("hug"))
check("2a. the hug played (pose_engaged, not lasting)",
      (t2.get("pose_engaged") or {}).get("verb") == "hug"
      and (t2.get("pose_engaged") or {}).get("lasting") is False)
check("2b. ...and no bind outlives the turn",
      ie.pose_of(A) is None and ie.pose_of(pid) is None)

# ===========================================================================
# 3. lie_beside: the free place beside her, lying.
# ===========================================================================
reset_talk()
_bed = {"id": BED, "name": "Probe Bed"}
pose_book.release(conn, pid)
_r3a = main.act_engine.perform_act(conn, npcA, "lie", target=_bed,
                                   in_parley=True, source="bracket", slot="a")
check("3a. (setup) she lies on :a", _r3a.get("ok")
      and (pose_book.get(conn, A, de.now_abs(conn)) or {}).get("station")
      == f"{BED}:a")
t3 = turn(_Fake(structured(reply="accept")), reach=player_reach("lie_beside"))
_rec_p = pose_book.get(conn, pid, de.now_abs(conn)) or {}
check("3b. the player lies on exactly :b",
      _rec_p.get("station") == f"{BED}:b" and _rec_p.get("verb") == "lie")
check("3c. ...bound to her (lie_beside, lasting)",
      (ie.pose_of(pid) or {}).get("verb") == "lie_beside"
      and A in (ie.pose_of(pid) or {}).get("partners", []))
check("3d. ...and the wire carries the bed place and his act",
      (((t3.get("pose_engaged") or {}).get("bed") or {}).get("station_id")
       == f"{BED}:b")
      and ((t3.get("player_act") or {}).get("pose") or {}).get("station_id")
      == f"{BED}:b")

# No bed under her: the offer is refused before anyone is asked.
reset_talk()
for _c in (A, pid):
    pose_book.release(conn, _c)
# bf1107 A-STATE-2: bed_plan now believes body_truth (the prompt's own
# resolver), which still reads her ACTED lie from the talk's pose map after
# the book was released - a soul no longer on the bed leaves that map too.
main.parley_poses.pop(A, None)
main.parley_poses.pop(pid, None)
_out3 = {}
_b, _e, _act, _reach3, _pc, _v3, _l = main._execute_player_tokens(
    conn, player, NPCS,
    [{"verb": "offer", "what": "lie_beside", "target_cid": A}],
    de.now_abs(conn), out=_out3)
# bf1107c M1 (user 11-07): with no bed under either, the pair lie down
# together on the floor where they stand - the offer is made, not refused.
check("3e. no bed under either: the offer is a floor lie (a reach), not refused",
      _reach3 is not None
      and not any(v.get("outcome") == "impossible" for v in _v3))

# Both places taken: refused cleanly too.
reset_talk()
main.act_engine.perform_act(conn, npcA, "lie", target=_bed, in_parley=True,
                            source="bracket", slot="a")
main.act_engine.perform_act(conn, npcB, "lie", target=_bed, in_parley=True,
                            source="bracket", slot="b")
_plan = hs.bed_plan(conn, A, pid, de.now_abs(conn), main.character_locations)
check("3f. a full bed has no place for him", _plan.get("ok") is False
      and _plan.get("why") == "full")
# bf1107 FX1 (Argon A-STATE-2): the menu names the BASE bed she lies on, and
# the partner on the other place reads as bedded.
_m3g = deed_menu.build_deed_menu(conn, npcA, ALL, None,
                                 locations=main.character_locations)
check("3g. the menu's lying_on is the base bed id (both places dropped)",
      _m3g.get("lying_on") == BED)
check("3h. ...and the soul on the bed's other place is bedded",
      B in (_m3g.get("bedded") or []))
for _c in (A, B, pid):
    pose_book.release(conn, _c)

# ===========================================================================
# 4. The intimate deeds: lie_with rolls once; be_intimate never; both fill.
# ===========================================================================
_frustrated_added = []
try:
    for _c in (A, pid):
        tte.add_temp_trait(conn, _c, "Frustrated", duration_minutes=600,
                           now_min=de.now_abs(conn), source="probe")
        _frustrated_added.append(_c)
except Exception as _tx:
    print(f"   (Frustrated could not be dealt: {_tx})")


def _frustrated(cid):
    r = rows("MATCH (c:Character {id: $c}) RETURN c.temp_traits", {"c": cid})
    return "Frustrated" in str(r[0][0] if r else "")


_fills = []
_orig_fill = needs_mod.fill


def _spy_fill(conn_, cid_, now_, why="", tag="needs", **d):
    _fills.append((cid_, why, d))
    return _orig_fill(conn_, cid_, now_, why=why, tag=tag, **d)


needs_mod.fill = _spy_fill
try:
    # 4a. The child deed outside an intimate hold: refused at the chip.
    reset_talk()
    _conceive.clear()
    _out4a = {}
    _b4a, _e4a, _a4a, _r4a, _p4a, _v4a, _l4a = main._execute_player_tokens(
        conn, player, NPCS,
        [{"verb": "offer", "what": "lie_together", "target_cid": A}],
        de.now_abs(conn), out=_out4a)
    check("4a. lie_together outside intimacy: no reach, an impossible "
          "verdict, a declined deed",
          _r4a is None
          and any(v.get("outcome") == "impossible" for v in _v4a)
          and any(d["style"] == "declined" for d in _out4a["deeds"]))
    # 4b. be_intimate with no bind: an INTIMATE EMBRACE, the fills, no roll.
    reset_talk()
    _fills.clear()
    t4b = turn(_Fake(structured(reply="accept")),
               reach=player_reach("be_intimate"))
    _p4b = ie.pose_of(pid) or {}
    check("4b. be_intimate begins an embrace whose nature is intimate",
          _p4b.get("verb") == "embrace" and _p4b.get("nature") == "intimate"
          and A in (_p4b.get("partners") or []))
    check("4c. ...Frustrated off both, love filled 'an intimacy shared', "
          "never a roll",
          not _frustrated(A) and not _frustrated(pid)
          and {c for c, w, d in _fills
               if w == "an intimacy shared" and d.get("love") == 60} >= {A, pid}
          and not _conceive)
    _stamp = rows("MATCH (c:Character {id: $c}) RETURN c.last_intimacy_min",
                  {"c": A})
    check("4d. ...last_intimacy_min stamped", bool(_stamp and _stamp[0][0]))
    # Intimacy begun again with the same soul in the same talk: no refill.
    _fills.clear()
    ie.clear_held_poses()
    turn(_Fake(structured(reply="accept")), reach=player_reach("be_intimate"))
    check("4e. intimacy's effects fire once per pair per talk",
          not any(w == "an intimacy shared" for _c, w, _d in _fills)
          and (ie.pose_of(pid) or {}).get("nature") == "intimate")
    # 4f. lie_together inside it: one bed, a COUPLING — and no roll yet.
    main.act_engine.perform_act(conn, npcA, "lie", target=_bed,
                                in_parley=True, source="bracket", slot="a",
                                bind_check=False)
    _conceive.clear()
    t4f = turn(_Fake(structured(reply="accept")),
               reach=player_reach("lie_with"))   # the legacy alias
    _rec4 = pose_book.get(conn, pid, de.now_abs(conn)) or {}
    check("4f. lie_together (via its alias lie_with) does NOT move him to "
          "the bed (user 11-05): he keeps his pose, the hold is a "
          "coupling, and NOTHING rolls on the accept",
          _rec4.get("station") != f"{BED}:b"
          and (ie.pose_of(pid) or {}).get("nature") == "coupling"
          and (ie.pose_of(pid) or {}).get("variant") != "lying"
          and not _conceive)
    from db import contact_engine as _ce_f2
    check("4f2. lie_together is no bed verb; lie_beside still is",
          "lie_together" not in _ce_f2.BED_VERBS
          and "lie_beside" in _ce_f2.BED_VERBS
          and "lie_together" in _ce_f2.CONCEIVING_VERBS)
    # 4g. The coupling's end: the lord's let-go. A man's `finish` rolls at
    # full; a woman's ending counts as a withdraw (the reduced factor).
    _man = PLAYER_GENDER == "Male"
    _out4g = {}
    main._execute_player_tokens(
        conn, player, NPCS, [{"verb": "let_go", "finish": "finish"}],
        de.now_abs(conn), out=_out4g)
    _want_p = lc.PLAYER_ACT_P * (1.0 if _man
                                 else lc.WITHDRAW_CONCEPTION_FACTOR)
    check(f"4g. the coupling's end rolls ONCE, player first, at "
          f"{'full' if _man else 'the withdraw factor'} "
          f"({'he' if _man else 'she'} ended it)",
          len(_conceive) == 1 and _conceive[0][0][1] == pid
          and _conceive[0][0][2] == A
          and abs(_conceive[0][0][4] - _want_p) < 1e-9
          and _conceive[0][1].get("allow_player") is True
          and ie.pose_of(pid) is None)
    # The same partner again in the same talk: no second roll.
    ie.begin_pose(conn, "embrace", [pid, A], de.now_abs(conn),
                  main.character_locations)
    ie.set_pose_nature(pid, "coupling")
    main._execute_player_tokens(
        conn, player, NPCS, [{"verb": "let_go", "finish": "finish"}],
        de.now_abs(conn), out={})
    check("4h. once per partner per talk", len(_conceive) == 1)
    # 4i. THE CLOSE PATH: the talk closing on a coupling ends it as a finish
    # (a roll) and main remembers the mother for /api/parley/leave's
    # debug_conceived (user 11-05). The roll itself is spied (None), so the
    # holder is checked through a stubbed close that reports a child.
    from db import bind_gate as _bg_4i
    _conceive.clear()
    main.bed_rolled_with.clear()
    ie.clear_held_poses()
    ie.begin_pose(conn, "embrace", [pid, A], de.now_abs(conn),
                  main.character_locations)
    ie.set_pose_nature(pid, "coupling")
    main._last_close_conceived = None
    main._close_couplings("probe close")
    check("4i. the parley closing on a coupling ends it and rolls once",
          len(_conceive) == 1 and ie.pose_of(pid) is None)
    ie.begin_pose(conn, "embrace", [pid, A], de.now_abs(conn),
                  main.character_locations)
    _o_cc = _bg_4i.close_couplings
    _bg_4i.close_couplings = lambda *a, **k: [{"partners": [pid, A],
                                              "conceived": A}]
    try:
        main._close_couplings("probe close 2")
    finally:
        _bg_4i.close_couplings = _o_cc
    ie.clear_held_poses()
    check("4j. the close path keeps the mother for the leave response's "
          "debug_conceived",
          main._last_close_conceived == A
          and (_bg_4i.debug_conceived(conn, main._last_close_conceived)
               or {}).get("mother") == A)
    main._last_close_conceived = None
finally:
    needs_mod.fill = _orig_fill
    for _c in (A, pid):
        pose_book.release(conn, _c)

# ===========================================================================
# 5. The bed referee does not run in a player's talk.
# ===========================================================================
check("5. the bed referee was never called in any player turn above",
      not _referee_calls)

# ===========================================================================
# 6. An NPC's offer at the player: contact_offer, then take / decline.
# ===========================================================================
reset_talk()
t6 = turn(_Fake(structured(acts=[{"verb": "offer", "target": "c0",
                                  "what": "embrace"}])))
check("6a. the NPC's offer at the player is his chip (contact_offer)",
      (t6.get("contact_offer") or {}).get("verb") == "embrace"
      and (t6.get("contact_offer") or {}).get("from_cid") == A
      and ie.pose_of(pid) is None)
main._pending_reach["offer"] = dict(t6["contact_offer"])
_out6 = {}
_b6, *_rest6 = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "take", "target_cid": A}],
    de.now_abs(conn), out=_out6)
check("6b. take binds them", (ie.pose_of(pid) or {}).get("verb") == "embrace"
      and A in (ie.pose_of(pid) or {}).get("partners", [])
      and main._pending_reach["offer"] is None)
check("6c. ...with a done deed and pose_engaged for the wire",
      any(d["style"] == "done" for d in _out6["deeds"])
      and (_out6.get("pose_engaged") or {}).get("verb") == "embrace")
reset_talk()
main._pending_reach["offer"] = {"verb": "kiss", "from_cid": A,
                                "from_name": npcA["name"]}
_out6d = {}
_b6d, _e6d, _a6d, _r6d, _pc6d, _v6d, _l6d = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "decline", "target_cid": A}],
    de.now_abs(conn), out=_out6d)
check("6d. decline binds nothing and spends the offer",
      ie.pose_of(pid) is None and main._pending_reach["offer"] is None)
check("6e. ...a declined deed (the player's) and a refused verdict",
      any(d["style"] == "declined" and d["who"] == pid
          for d in _out6d["deeds"])
      and any(v.get("outcome") == "refused" for v in _v6d)
      and any("turns" in (b or "") for b in _b6d))
# An NPC's bed offer: she lies on :a, asks him to lie with her; he takes.
reset_talk()
for _c in (A, pid):
    pose_book.release(conn, _c)
main.act_engine.perform_act(conn, npcA, "lie", target=_bed, in_parley=True,
                            source="bracket", slot="a")
main._pending_reach["offer"] = {"verb": "lie_beside", "from_cid": A,
                                "from_name": npcA["name"]}
_out6f = {}
_r6f = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "take"}], de.now_abs(conn), out=_out6f)
check("6f. taking her lie_beside lays him on her bed's free place",
      (pose_book.get(conn, pid, de.now_abs(conn)) or {}).get("station")
      == f"{BED}:b"
      and (ie.pose_of(pid) or {}).get("verb") == "lie_beside"
      and (_r6f[2] or {}).get("ok"))
for _c in (A, pid):
    pose_book.release(conn, _c)

# ===========================================================================
# 7. Letting go: the player's token; an NPC's act.
# ===========================================================================
reset_talk()
ie.begin_pose(conn, "embrace", [pid, A], de.now_abs(conn),
              main.character_locations)
_out7 = {}
_b7, _e7, _a7, _r7, _pc7, _v7, _l7 = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "let_go"}], de.now_abs(conn), out=_out7)
check("7a. the player's let_go ends his bind (both sides)",
      ie.pose_of(pid) is None and ie.pose_of(A) is None
      and (_out7.get("pose_broken") or {}).get("why") == "released")
check("7b. ...with a done deed line and a beat for the transcript",
      any(d["style"] == "done" and d["who"] == pid for d in _out7["deeds"])
      and _b7)
_out7c = {}
_b7c, _e7c, _a7c, _r7c, _pc7c, _v7c, _l7c = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "let_go"}], de.now_abs(conn), out=_out7c)
check("7c. a let_go with nothing held says so",
      any(v.get("outcome") == "impossible" for v in _v7c))
reset_talk()
ie.begin_pose(conn, "dance", [A, pid], de.now_abs(conn),
              main.character_locations)
t7 = turn(_Fake(structured(acts=[{"verb": "let_go"}])))
check("7d. an NPC's let_go act ends the dance",
      ie.pose_of(A) is None and ie.pose_of(pid) is None
      and (t7.get("pose_broken") or {}).get("why") == "released")
check("7e. ...a done deed line, hers",
      ("done", A) in styles(t7))

# ===========================================================================
# 8. The player's path: no checker, no extra LLM call.
# ===========================================================================
_cm_calls.clear()
reset_talk()
f8 = _Fake(structured(reply="accept"))
turn(f8, reach=player_reach("kiss"))
check("8a. one LLM call for the whole turn (no second ask, no referee)",
      len(f8.calls) == 1)
check("8b. consent_mechanical never called in the player's path",
      not _cm_calls)

# ===========================================================================
# 10b. An NPC's offer at a MEMBER waits for that member's own turn; at a
#      bystander it draws her into the talk and waits likewise (10f-10k).
# ===========================================================================
reset_talk(members=(A, B))
_alias_B = None
t10 = turn(_Fake(structured(acts=[{"verb": "offer", "target": B,
                                   "what": "dance"}])))
check("10b. an offer at a member is held, not settled",
      ie.pose_of(B) is None
      and (main.parley_pending_offers.get(B) or {}).get("verb") == "dance")
f10 = _Fake(structured(reply="accept"))
t10b = turn(f10, winner=npcB)
_sch10 = (f10.schemas() or [{}])[0]
check("10c. ...put to her on her own turn: reply_to_offer required",
      "reply_to_offer" in (_sch10.get("required") or []))
check("10d. ...and her accept binds the two NPCs",
      (ie.pose_of(B) or {}).get("verb") == "dance"
      and A in (ie.pose_of(B) or {}).get("partners", [])
      and B not in main.parley_pending_offers)
check("10e. ...a done deed line, no player verdict",
      ("done", A) in styles(t10b) and t10b.get("reach_verdict") is None)
# BYSTANDER (user 2026-11-08, "consent is always an LLM question through the
# parley prompt"): the offer DRAWS her into the talk and is held; the
# mechanical mind is never asked (monkeypatched to raise).
def _cm_raises(*a, **kw):
    raise AssertionError("consent_mechanical called for a bystander offer")


ce.consent_mechanical = _cm_raises
reset_talk(members=(A,))
for _c in (A, B, C):
    move_engine._write_both(_c, ROOM)
_cm_calls.clear()
t10f = turn(_Fake(structured(acts=[{"verb": "offer", "target": C,
                                    "what": "hug"}])))
check("10f. a bystander's offer is not settled by the mechanical mind",
      ie.pose_of(C) is None and not _cm_calls)
check("10f2. ...she is drawn into the talk",
      C in main.active_parley_members)
check("10f3. ...the offer is held for her own turn",
      (main.parley_pending_offers.get(C) or {}).get("verb") == "hug")
check("10f4. ...and the floor is owed to her",
      (getattr(main, "parley_owed_addressee", None) or {}).get("cid") == C)
check("10f5. ...a roster 'joined' event names her",
      any(e.get("cid") == C and e.get("kind") == "joined"
          for e in (t10f.get("roster_events") or [])))
check("10f7. ...the entry reason keeps the offer that drew her in (not "
      "overwritten by 'called you in')",
      "offered you" in (main.parley_entry_reason.get(C) or "")
      and "called you in" not in (main.parley_entry_reason.get(C) or ""))
f10h = _Fake(structured(reply="accept"))
turn(f10h, winner=npcC)
check("10f6. ...she answers on her own turn (reply_to_offer required) and "
      "accepts: a hug plays",
      "reply_to_offer" in ((f10h.schemas() or [{}])[0].get("required") or [])
      and C not in main.parley_pending_offers)

# ...an offer that cannot reach her (asleep, or walking off) LAPSES: no roll,
# no settle, no hold, a fixed beat.
_orig_asleep = vl._asleep
vl._asleep = lambda conn_, cid_, now_: cid_ == C
reset_talk(members=(A,))
for _c in (A, B, C):
    move_engine._write_both(_c, ROOM)
t10i = turn(_Fake(structured(acts=[{"verb": "offer", "target": C,
                                    "what": "hug"}])))
check("10i. an asleep bystander: offer lapses (not drawn in, not held, "
      "not settled)",
      C not in main.active_parley_members
      and C not in main.parley_pending_offers and ie.pose_of(C) is None)
check("10i2. ...with the lapse beat in the deeds",
      any("does not reach" in (d.get("text") or "")
          for d in (t10i.get("deeds") or [])))
vl._asleep = _orig_asleep
_orig_walk = ie.walking_cids
ie.walking_cids = lambda: {C}
reset_talk(members=(A,))
for _c in (A, B, C):
    move_engine._write_both(_c, ROOM)
turn(_Fake(structured(acts=[{"verb": "offer", "target": C, "what": "hug"}])))
check("10j. a bystander walking off: lapses too",
      C not in main.active_parley_members
      and C not in main.parley_pending_offers)
ie.walking_cids = _orig_walk
check("10k. ...and consent_mechanical was never reached", not _cm_calls)

# ---- review fixes (Argon, 11-08) -------------------------------------------
HUG_C = [{"verb": "offer", "target": C, "what": "hug"}]


def _drawn(t=None):
    return (C in main.active_parley_members
            or C in main.parley_pending_offers or ie.pose_of(C) is not None)


# 10l. A lord's claim already stands (he addressed B; A cuts in and offers C):
#      the claim is kept, C is drawn in, and C is floored to answer next,
#      after B, before the offer lapses.
reset_talk(members=(A, B))
for _c in (A, B, C):
    move_engine._write_both(_c, ROOM)
main.parley_owed_addressee = {"cid": B, "label": npcB["name"]}
main.parley_turn_count = 4
turn(_Fake(structured(acts=HUG_C)))
check("10l. owed addressee kept (the lord's claim first); C drawn in, held",
      (main.parley_owed_addressee or {}).get("cid") == B
      and C in main.active_parley_members
      and (main.parley_pending_offers.get(C) or {}).get("verb") == "hug")
_bids = {}


def _fake_bid_query(ai, npcs_, hist, player_, conn_, tally=""):
    return ({n["name"]: dict(_bids.get(n["id"], {"bid": 1}), interrupt=False,
                             motive="m") for n in npcs_}, "bp")


_orig_ubq = main.run_unified_bid_query
main.run_unified_bid_query = _fake_bid_query
_sess10 = parley_turn._session_for(main, player)
# round 1: B (addressed) wins; C and A bid 6 / 2. Last voice is A.
_bids = {A: {"bid": 2}, B: {"bid": 3}, C: {"bid": 6}}
_h1 = [(player["name"], "Hm."), (npcA["name"], "Care to dance, friend?")]
_r1 = parley_turn.select_speaker(main, conn, _Fake(structured()), player, NPCS,
                                 NPC_DICT, _h1, one_on_one=False,
                                 sess=_sess10)
check("10l2. round 1: the addressed B has the floor (claim first)",
      _r1.get("winning_id") == B)
# B has spoken: the claim is met. Round 2: C answers, though B and A bid more.
main.parley_owed_addressee = None
main.parley_turn_count = 5
_bids = {A: {"bid": 6}, B: {"bid": 6}, C: {"bid": 1}}
_h2 = [(player["name"], "Hm."), (npcB["name"], "Aye, my lord.")]
_r2 = parley_turn.select_speaker(main, conn, _Fake(structured()), player, NPCS,
                                 NPC_DICT, _h2, one_on_one=False,
                                 sess=_sess10)
check("10l3. round 2: the drawn-in C speaks next, before the offer lapses",
      _r2.get("winning_id") == C)
# a plain held offer at a member earns no such favour (narrow): B holds one.
main.parley_pending_offers.clear()
hs.hold_offer(_sess10, B, "hug", A, npcA["name"])
_h3 = [(player["name"], "Hm."), (npcC["name"], "Hello.")]
_bids = {A: {"bid": 6}, B: {"bid": 1}, C: {"bid": 1}}
_r3 = parley_turn.select_speaker(main, conn, _Fake(structured()), player, NPCS,
                                 NPC_DICT, _h3, one_on_one=False,
                                 sess=_sess10)
check("10l4. an ordinary member's held offer is not floored (unchanged)",
      _r3.get("winning_id") == A)
main.run_unified_bid_query = _orig_ubq
main.parley_owed_addressee = None

# 10m. A placeholder that stays thin after the mint call (it returns None
#      without raising): the offer lapses, nobody is drawn in.
_orig_gen = main.generate_placeholder_character_on_demand
main.generate_placeholder_character_on_demand = lambda conn_, cid_: None
conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = true",
             {"id": C})
reset_talk(members=(A,))
for _c in (A, B, C):
    move_engine._write_both(_c, ROOM)
t10m = turn(_Fake(structured(acts=HUG_C)))
check("10m. a mint that leaves the sheet thin: the offer lapses, C not drawn",
      not _drawn()
      and any("does not reach" in (d.get("text") or "")
              for d in (t10m.get("deeds") or [])))
conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
             {"id": C})
main.generate_placeholder_character_on_demand = _orig_gen

# 10n. The wrong souls: another room, behind a shut door, sneak-hidden.
_other = rows("MATCH (r:LocationNode) WHERE r.id <> $r AND r.id <> $b "
              "RETURN r.id LIMIT 1", {"r": ROOM, "b": BED})
if _other:
    reset_talk(members=(A,))
    for _c in (A, B):
        move_engine._write_both(_c, ROOM)
    move_engine._write_both(C, _other[0][0])
    turn(_Fake(structured(acts=HUG_C)))
    check("10n. a soul in another room than the talk's: lapses", not _drawn())
    move_engine._write_both(C, ROOM)
reset_talk(members=(A,))
for _c in (A, B, C):
    move_engine._write_both(_c, ROOM)
main.door_parley.clear()
main.door_parley["cid"] = A
main.door_parley["door_open"] = False
turn(_Fake(structured(acts=HUG_C)))
check("10o. a talk across a shut door: no bystander is drawn", not _drawn())
main.door_parley.clear()
_orig_sh = main._sneak_hidden
main._sneak_hidden = lambda o_, c_, f_=None: c_ == C
reset_talk(members=(A,))
turn(_Fake(structured(acts=HUG_C)))
check("10p. a soul the sneak rules hide from the lord: lapses", not _drawn())
main._sneak_hidden = _orig_sh
_sess10b = parley_turn._session_for(main, player)
check("10q. the lord himself is never a bystander",
      parley_turn._bystander_barrier(main, conn, _sess10b, A, pid)
      == "the lord himself")
check("10q2. ...and a plain present soul passes the barrier",
      parley_turn._bystander_barrier(main, conn, _sess10b, A, C) is None)

# 10r. The bracket lane names its target by WORD (target_cid None): the pre-gates
#      must still see her (resolution now runs above them). Her offer is refused, not held.
reset_talk(members=(A, B))
for _c in (A, B, C):
    move_engine._write_both(_c, ROOM)
# The bracket lane's shape is a handshake result with a target WORD and no
# target_id: strip the id off the structured result for this one turn, and
# borrow the child-deed gate (no bracket verb IS lie_together): `hug` is made
# to need an intimate hold.
_orig_es = dax.execute_structured


def _es_no_ids(*a_, **kw_):
    res = _orig_es(*a_, **kw_)
    for _r in res or []:
        if _r.get("kind") == "handshake":
            _r.pop("target_id", None)
    return res


dax.execute_structured = _es_no_ids
ce.NEEDS_INTIMACY.add("hug")
t10r = turn(_Fake(structured(acts=[{"verb": "offer", "target": B,
                                    "what": "hug"}])))
ce.NEEDS_INTIMACY.discard("hug")
dax.execute_structured = _orig_es
check("10r. a by-name bracket offer meets the pre-gate (refused, not drawn in)",
      B not in main.parley_pending_offers and ie.pose_of(B) is None
      and any(d.get("style") == "declined"
              for d in (t10r.get("deeds") or [])))
ce.consent_mechanical = _spy_cm

# ===========================================================================
# 10g. /api/contact asks nobody now: a handshake verb is an offer token.
# ===========================================================================
try:
    main.contact_request(A, main.ContactRequest(verb="lie_beside"))
    check("10g. /api/contact refuses a handshake verb", False)
except HTTPException as _e10:
    check("10g. /api/contact refuses a handshake verb (409, the token named)",
          _e10.status_code == 409
          and ((_e10.detail or {}).get("token") or {}).get("what")
          == "lie_beside")

# ===========================================================================
# 9. The deeds payload, on /api/chat's own wire.
# ===========================================================================
reset_talk()
_orig_ai = main.ai_client
f9 = _Fake(structured(reply="decline", speech="No, my lord."))
main.ai_client = f9
_cm_calls.clear()
try:
    r9 = main.post_chat_turn(main.ChatRequest(
        message="Come, let me hold you.",
        tokens=[{"verb": "offer", "what": "embrace", "target_cid": A}],
        to_npc=A))
except Exception as _cx:
    print(f"   /api/chat raised: {_cx}")
    r9 = {}
finally:
    main.ai_client = _orig_ai
_d9 = r9.get("deeds") or []
print(f"   /api/chat deeds: {_d9}")
check("9a. /api/chat ships `deeds` with a declined line for the refusal",
      any(d.get("style") == "declined" and d.get("who") == A and d.get("text")
          for d in _d9))
# `phase` (2026-09-27): 'before' for the player's own chips, which read
# ahead of the reply; 'after' for what the reply carried.
check("9b. ...each entry exactly {who, text, style, phase}",
      _d9 and all(set(d) == {"who", "text", "style", "phase"}
                  and d["phase"] in ("before", "after") for d in _d9))
check("9c. ...and the dialogue call carried the required reply",
      any("reply_to_offer" in (s.get("required") or [])
          for s in f9.schemas()))
check("9d. ...no checker in the chat path either", not _cm_calls)
_schema_calls = [c for c in f9.calls
                 if (c.get("response_format") or {}).get("type")
                 == "json_schema"]
print(f"   /api/chat LLM calls: {len(f9.calls)} "
      f"(json_schema turns: {len(_schema_calls)})")
check("9e. ...one structured turn, and no referee call",
      len(_schema_calls) == 1 and not _referee_calls)
reset_talk()
main.act_engine.perform_act(conn, npcA, "stand", in_parley=True,
                            source="bracket")
_m9 = deed_menu.build_deed_menu(conn, npcA, ALL, None,
                                locations=main.character_locations)
_bed_alias = deed_menu.alias_for(_m9, f"{BED}:a")
t9g = turn(_Fake(structured(acts=[{"verb": "lie", "target": _bed_alias}])))
check("9f. an NPC's executed act is a done deed line (lie on the bed)",
      any(d.get("style") == "done" and d.get("who") == A
          and "Probe Bed".lower() in (d.get("text") or "").lower()
          for d in (t9g.get("deeds") or [])))
for _c in (A, B, C, pid):
    pose_book.release(conn, _c)

# ===========================================================================
# 11. bf1107c M1 - the intimacy menu (user 11-07)
# ===========================================================================
_mw = {"lie_together_open": True}
check("11a. offer_whats: an already-intimate target loses be_intimate only",
      "be_intimate" not in deed_menu.offer_whats(_mw, intimate=True)
      and "be_intimate" in deed_menu.offer_whats(_mw))
_nm_lt = ce.MODEL_WHAT_NAMES.get("lie_together", "lie_together")
check("11b. offer_whats: a same-sex target loses intercourse, keeps be_intimate",
      _nm_lt not in deed_menu.offer_whats(_mw, same_sex=True)
      and "be_intimate" in deed_menu.offer_whats(_mw, same_sex=True)
      and _nm_lt in deed_menu.offer_whats(_mw))
_byg = {}
for _r in _grown_all:
    if (_r[3] or "") in ("Male", "Female"):
        _byg.setdefault(_r[3], []).append(_r[0])
_pair_ss = next(((v[0], v[1]) for v in _byg.values() if len(v) >= 2), None)
_pair_op = ((_byg["Male"][0], _byg["Female"][0])
            if _byg.get("Male") and _byg.get("Female") else None)
check("11c. opposite_sex reads the conception path's sex test",
      (not _pair_ss or not hs.opposite_sex(conn, *_pair_ss))
      and (not _pair_op or hs.opposite_sex(conn, *_pair_op)))
ie.clear_held_poses()
if _pair_ss:
    _x, _y = _pair_ss
    for _c in (_x, _y):
        move_engine._write_both(_c, ROOM)
        pose_book.release(conn, _c)
    _dx = {"id": _x, "name": "Xa", "roles": []}
    _dy = {"id": _y, "name": "Ya", "roles": []}
    _locs = dict(main.character_locations)
    _locs[_x] = _locs[_y] = ROOM
    # 11d. be_intimate begins the hold; a SECOND is ignored quietly.
    _o1 = hs.settle(conn, "be_intimate", _dx, _dy, True, de.now_abs(conn),
                    locations=_locs, intimacy_mode="play")
    check("11d. be_intimate between two of one sex begins an intimate hold",
          _o1.get("done") and (ie.pose_of(_x) or {}).get("nature") == "intimate")
    _o2 = hs.settle(conn, "be_intimate", _dx, _dy, True, de.now_abs(conn),
                    locations=_locs, intimacy_mode="play")
    check("11e. ...a second be_intimate on it is a quiet no-op (no line)",
          not _o2.get("done") and not _o2.get("line")
          and (ie.pose_of(_x) or {}).get("nature") == "intimate")
    # 11f. intercourse between two of one sex: refused, nothing settles.
    _o3 = hs.settle(conn, "lie_together", _dx, _dy, True, de.now_abs(conn),
                    locations=_locs, intimacy_mode="play")
    check("11f. intercourse between two of one sex is refused with a line, "
          "the hold stays intimate (not a coupling)",
          not _o3.get("done") and _o3.get("line")
          and (ie.pose_of(_x) or {}).get("nature") == "intimate")
    # 11g. lie_beside with no bed in the room: the pair lie on the floor.
    ie.clear_held_poses()
    ie.begin_pose(conn, "embrace", [_x, _y], de.now_abs(conn), _locs,
                  by_cid=_x)
    _orig_aff = main.act_engine.affordances_for
    main.act_engine.affordances_for = lambda c_, r_: {"assets": []}
    try:
        _plan = hs.bed_plan(conn, _y, _x, de.now_abs(conn), _locs)
    finally:
        main.act_engine.affordances_for = _orig_aff
    check("11g. lie_beside with no bed in the room: a FLOOR plan for both "
          "bodies (not no_bed)",
          (not _plan.get("ok")) is False and _plan.get("floor")
          and _plan.get("also") and _plan["also"]["mover"] != _plan["mover"])
else:
    print("   (no same-sex pair in this world: 11d-11g skipped)")
for _c in (A, B, C, pid):
    pose_book.release(conn, _c)
ie.clear_held_poses()

# ===========================================================================
# 12. BODY AUTHORITY P1b: a hold's end says where bodies go, and the server's
#     book follows the walk (hug leaves chairs; astride claims none).
# ===========================================================================
from db import body_truth as bt      # noqa: E402
from db import bind_gate as bg       # noqa: E402
CH1, CH2 = "loc_handshakeprobe_ch1", "loc_handshakeprobe_ch2"
for _i, _ch in enumerate((CH1, CH2)):
    probe_fixtures.create_cypher(conn,
        "CREATE (a:LocationNode {id: $id, name: 'Probe Chair', "
        "type: 'AssetPoint', x: 0.0, y: 0.0, elevation: 0.0, local_x: $lx, "
        "local_y: 0.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
        "blob: $b})",
        {"id": _ch, "lx": 3.0 + _i, "b": json.dumps({"yaw": 0.0})})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
                 "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": _ch})


def _seat(cid, ch):
    pose_book.release(conn, cid)
    return pose_book.claim(conn, cid, ROOM, {"id": ch, "name": "Probe Chair"},
                           "sit", de.now_abs(conn), src="bracket")


def _station(cid):
    return (pose_book.peek(conn, cid, de.now_abs(conn)) or {}).get("station")


reset_talk()
_seat(A, CH1)
_seat(B, CH2)
hs.settle(conn, "hug", npcA, npcB, True, de.now_abs(conn),
          locations=main.character_locations, player_id=pid)
check("12a. a hug taken by two on separate chairs leaves both chairs free "
      "on the server", not _station(A) and not _station(B))
# Two seated on TWO chairs (bed-council B1.5, the one sit/stand law): an
# embrace cannot reach across the room - both rise and meet standing (two on
# ONE bench or bed stay: bind_rules_probe BA2-3).
reset_talk()
_seat(A, CH1)
_seat(B, CH2)
hs.settle(conn, "embrace", npcA, npcB, True, de.now_abs(conn),
          locations=main.character_locations, player_id=pid)
check("12b. an embrace between souls on two chairs: both rise (B1.5)",
      not _station(A) and not _station(B))
_rel12 = hs.release(conn, A, de.now_abs(conn))
_br12 = bt.broken_dict(conn, _rel12, "released")
check("12c. its pose_broken carries bodies, one per partner, both standing",
      set(_br12.get("bodies") or {}) == {A, B} and _br12["why"] == "released"
      and _br12["verb"] == "embrace" and "finish" in _br12
      and all((_br12["bodies"].get(c) or {}).get("posture") == "stand"
              for c in (A, B)))
# Standing partners: the end reads stand, in body_truth AND in resolve_room.
reset_talk()
pose_book.release(conn, A)
pose_book.release(conn, B)
ie.begin_pose(conn, "kiss", [A, B], de.now_abs(conn), main.character_locations)
_rel12d = hs.release(conn, A, de.now_abs(conn))
_br12d = bt.broken_dict(conn, _rel12d, "faded")
check("12d. a standing partner reads stand in the bodies",
      all((_br12d["bodies"].get(c) or {}).get("posture") == "stand"
          for c in (A, B)))
_tr12, _ = bt.resolve_room(conn, ROOM, [A, B], de.now_abs(conn),
                           M=main, write=True)
check("12e. ...and in the next resolve_room(write=True): no schedule seat",
      all((_tr12.get(c) or {}).get("posture") == "stand" for c in (A, B)))
# Astride: the rider claims no furnishing, any prior chair is released.
reset_talk()
_seat(A, CH1)
_p12 = {"verb": "sit", "change": "astride", "effect": "astride",
        "variant": "astride", "pose": {"partners": [A, B]}}
ie.begin_pose(conn, "embrace", [A, B], de.now_abs(conn),
              main.character_locations)
bg.astride(conn, npcA, _p12)
_t12 = bt.body_truth(conn, A, room_id=ROOM, now_min=de.now_abs(conn), M=main)
check("12f. astride leaves no chair for the rider and no station in her "
      "body truth",
      not _station(A) and _t12 and _t12.get("on") == B
      and not _t12.get("station_id") and not _t12.get("asset_id")
      and _t12.get("posture") == "seat")
for _c in (A, B):
    pose_book.release(conn, _c)
ie.clear_held_poses()

# 13. REVIEW FIXES (p1): the walker test counts what the client counts.
_locs13 = {A: ROOM, B: ROOM, pid: ROOM}
_now13 = de.now_abs(conn)
for _c in (A, B, pid):
    pose_book.release(conn, _c)
# 13a. a schedule-seated diner (verb None) counts as seated: HAND IN HAND
# she stays seated and the standing partner is the one who walks; a KISS
# (bed-council B1.5) stands her too - the stander kissed air over her.
pose_book.claim(conn, A, ROOM, {"id": CH1, "name": "Probe Chair"}, None,
                _now13, src="assigned")
hs._walkers_off_furniture(conn, "hold_hands", A, B, _now13, _locs13, pid)
check("13a. a schedule-seated soul keeps her chair hand in hand",
      _station(A) == CH1)
check("13b. ...and the standing partner is the one booked to the floor",
      (pose_book.peek(conn, B, _now13) or {}).get("verb") == "stand")
# "DEPENDS WHO STARTS IT" (user 12-02): A, seated, reaches UP for B -
# she rises to meet him, and the client is told to stand her.
_mv13 = hs._walkers_off_furniture(conn, "kiss", A, B, _now13, _locs13, pid)
check("13a2. ...but HER kiss up at a stander stands her to meet him",
      not _station(A)
      and (pose_book.peek(conn, A, _now13) or {}).get("verb") == "stand"
      and [m["cid"] for m in _mv13] == [A]
      and _mv13[0]["pose"]["kind"] == "stand", _mv13)
# 13c. a bare-floor sit counts as seated: her embrace up stands her.
for _c in (A, B):
    pose_book.release(conn, _c)
pose_book.hold_floor(conn, A, ROOM, "sit", _now13, src="act")
hs._walkers_off_furniture(conn, "embrace", A, B, _now13, _locs13, pid)
check("13c. a floor sitter reaching up rises for an embrace; the other stands",
      (pose_book.peek(conn, A, _now13) or {}).get("verb") == "stand"
      and (pose_book.peek(conn, B, _now13) or {}).get("verb") == "stand")
# 13f-13k. THE STANDER STARTS IT (user 12-02): B, standing, reaches for A,
# who is down - B comes down to her (hs._stander_comes_down).
BENCH13 = "loc_handshakeprobe_bench"
probe_fixtures.create_cypher(conn,
    "CREATE (a:LocationNode {id: $id, name: 'Probe Bench', "
    "type: 'AssetPoint', x: 0.0, y: 0.0, elevation: 0.0, local_x: 6.0, "
    "local_y: 0.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
    "blob: $b})", {"id": BENCH13, "b": json.dumps({"yaw": 0.0})})
conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
             "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": BENCH13})
_bench13 = {"id": BENCH13, "name": "Probe Bench"}
move_engine._write_both(C, ROOM)


def _stander13(verb, nature="tender"):
    ie.clear_held_poses()
    ie.begin_pose(conn, verb, [B, A], _now13, main.character_locations,
                  by_cid=B)
    if nature != "tender":
        ie.set_pose_nature(B, nature)
    return hs._walkers_off_furniture(conn, verb, B, A, _now13,
                                     main.character_locations, pid)


def _verb13(cid):
    return (pose_book.peek(conn, cid, _now13) or {}).get("verb")


for _c in (A, B, C, pid):
    pose_book.release(conn, _c)
pose_book.claim(conn, A, ROOM, _bed, "lie", _now13, slot="a", src="act")
_mv13f = _stander13("kiss")
check("13f. he lies abed, she kisses him standing: he sits up on his half, "
      "she sits on the bed's edge beside him, born seated 'beside'",
      _station(A) == BED + ":a" and _verb13(A) == "sit"
      and _station(B) == BED + ":b" and _verb13(B) == "sit"
      and (ie.pose_of(B) or {}).get("variant") == "beside"
      and {m["cid"] for m in _mv13f} == {A, B},
      (_station(A), _station(B), ie.pose_of(B), _mv13f))
for _c in (A, B, C):
    pose_book.release(conn, _c)
pose_book.claim(conn, A, ROOM, _bench13, "sit", _now13, slot="b", src="act")
pose_book.claim(conn, C, ROOM, _bench13, "sit", _now13, slot="a", src="act")
_stander13("embrace")
check("13g. on a bench with a third at her one side, the stander takes "
      "the place at her OTHER side",
      _station(B) == BENCH13 + ":c" and _station(A) == BENCH13 + ":b"
      and _station(C) == BENCH13 + ":a"
      and (ie.pose_of(B) or {}).get("variant") == "beside",
      (_station(A), _station(B), _station(C)))
for _c in (A, B, C):
    pose_book.release(conn, _c)
pose_book.claim(conn, A, ROOM, _bench13, "sit", _now13, slot="a", src="act")
pose_book.claim(conn, C, ROOM, _bench13, "sit", _now13, slot="b", src="act")
_stander13("kiss")
check("13h. no place BESIDE her (the far end is free, not beside): a tender "
      "kiss stands her to meet him; the third keeps his seat",
      not _station(A) and _verb13(A) == "stand" and _verb13(B) == "stand"
      and _station(C) == BENCH13 + ":b")
for _c in (A, B, C):
    pose_book.release(conn, _c)
_seat(A, CH1)
_stander13("kiss")
check("13i. her single chair, a tender kiss: she rises (no kneel shape)",
      not _station(A) and _verb13(A) == "stand")
_seat(A, CH1)
_mv13j = _stander13("kiss", nature="intimate")
check("13j. her single chair, an intimate kiss: he kneels at her feet, she "
      "keeps her chair (kneel_before_seated, his)",
      _station(A) == CH1 and _verb13(B) == "kneel"
      and (ie.pose_of(B) or {}).get("variant") == "kneel_before_seated"
      and (ie.pose_of(B) or {}).get("variant_by") == B
      and [m["cid"] for m in _mv13j] == [B], (ie.pose_of(B), _mv13j))
for _c in (A, B, C):
    pose_book.release(conn, _c)
pose_book.claim(conn, A, ROOM, _bed, "lie", _now13, slot="a", src="act")
ie.clear_held_poses()
ie.begin_pose(conn, "kiss", [A, B], _now13, main.character_locations, by_cid=A)
hs._walkers_off_furniture(conn, "kiss", A, B, _now13,
                          main.character_locations, pid)
check("13k. he reaches UP from the bed to kiss her standing: he rises",
      not _station(A) and _verb13(A) == "stand" and _verb13(B) == "stand")
ie.clear_held_poses()
for _c in (A, B, C):
    pose_book.release(conn, _c)
# 13d. a walker on a non-stand floor hold is booked stand; the player walks too.
for _c in (A, B, pid):
    pose_book.release(conn, _c)
pose_book.hold_floor(conn, B, ROOM, "kneel", _now13, src="act")
_seat(pid, CH1)
_seat(A, CH2)
hs._walkers_off_furniture(conn, "hug", A, B, _now13, _locs13, pid)
check("13d. a hug stands a kneeling soul up in the book",
      (pose_book.peek(conn, B, _now13) or {}).get("verb") == "stand")
hs._walkers_off_furniture(conn, "hug", pid, A, _now13, _locs13, pid)
check("13e. the player's own chair is released when he hugs from it",
      not _station(pid))
for _c in (A, B, pid):
    pose_book.release(conn, _c)

# ---------------------------------------------------------------------------
ce.consent_mechanical = _orig_cm
if _orig_ref is None:
    del main.classify_consummation
else:
    main.classify_consummation = _orig_ref
lc.attempt_conception = _orig_ac
ie.clear_held_poses()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
