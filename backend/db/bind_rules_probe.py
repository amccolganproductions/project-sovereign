"""
Bind rules probe — what a change of body does to a lasting two-body hold
(the user-approved bind table of 2026-09-27, and its later design changes:
intimacy as a layer, the nature of the hold, the shift, astride, the pair
poses, and the coupling's end).

What this pins:

  T.  Every table cell through bind_rules.rule(), against the approved table
      transcribed here; every (bind, change) cell answers a known effect.
  I.  Intimacy: a posture change never ends an intimate hold; a walk, a
      strike, leaving and a station still do.
  S.  The server enforcement, through its real lanes (the player's tokens,
      an NPC's structured acts, /api/act): embrace+sit (lap), embrace+lie
      (both on the bed's two places), embrace+kneel (solo, waist),
      dance+sit (ends), hold_hands+kneel (solo), lie_beside+stand (ends),
      an intimate kneel (solo), a strike ending a bind (dealt and taken), a
      blocked change refused (arm-in-arm, turning away).
  F.  The face act, outside a bind (the body turns) and inside (the table).
  L.  The three lap variants through the face act.
  H.  The shift: every context's valid positions, and a refused one.
  A.  Astride only while intimate.
  K.  The pair poses: kneeling before the seated, formed in either order.
  N.  Nature transitions (tender -> intimate -> coupling; never a downgrade).
  C.  The coupling's end: a man's withdraw rolls at the reduced factor, a
      finish at full, a woman's end counts as a withdraw, a strike rolls
      nothing, the parley closing rolls (a finish); an intimate end never
      rolls; a same-sex coupling never rolls.
  G.  The grammar: `finish` on let_go only for a coupling's MAN; `shift`
      only where a context allows; `face` offered; lie_together only while
      intimate. The finish choice the client reads (chooses_finish), for a
      male and a female lord.
  Y.  The sync tripwire (bindRules.ts == bind_rules.mirror_data()).

The LLM is a fake that returns canned structured turns. Runs on a COPY of
the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe bind_rules_probe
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
import act_engine      # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import bind_rules as br      # noqa: E402
from db import bind_gate as bg       # noqa: E402
from db import contact_engine as ce  # noqa: E402
from db import body_truth            # noqa: E402
from db import deed_menu, pose_book  # noqa: E402
from db import handshake as hs       # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import sync_check            # noqa: E402
from db.ages import is_infant        # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=None):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)
    if not cond and detail is not None:
        print("     got: " + (detail if isinstance(detail, str)
                              else repr(detail)))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# ===========================================================================
# T. The table, cell by cell (pure — no world needed).
# ===========================================================================
B, S, E, X = "both", "solo", "ends", "blocked"
APPROVED = {
    # the user's table (2026-09-27), as given
    ("embrace", "sit"): (B, "lap_sideways"), ("embrace", "lie"): (B, "lying"),
    ("embrace", "kneel"): (S, "waist"), ("embrace", "stand"): (B, None),
    ("embrace", "face_away"): (S, "from_behind"),
    ("embrace", "use_station"): (E, None), ("embrace", "walk"): (E, None),
    ("embrace", "strike"): (E, None),
    ("kiss", "sit"): (B, "beside"), ("kiss", "lie"): (B, "lying"),
    ("kiss", "kneel"): (B, "kneeling"), ("kiss", "stand"): (B, None),
    ("kiss", "face_away"): (E, None), ("kiss", "walk"): (E, None),
    ("kiss", "strike"): (E, None),
    ("dance", "sit"): (E, None), ("dance", "lie"): (E, None),
    ("dance", "kneel"): (E, None), ("dance", "face_away"): (S, "spin"),
    ("dance", "walk"): (E, None), ("dance", "strike"): (E, None),
    ("hold_hands", "sit"): (B, "beside"), ("hold_hands", "lie"): (B, "beside"),
    ("hold_hands", "kneel"): (S, None), ("hold_hands", "stand"): (S, None),
    ("hold_hands", "face_away"): (S, None),
    # CHANGED BY plans/walk-together.md law 1 (P1, 2026-10-11): hand in hand is
    # a WALKING hold, so its walk is solo like arm's (was `ends`, the user's
    # 2026-09-27 table). The stationary holds below keep theirs.
    ("hold_hands", "walk"): (S, None),
    ("hold_hands", "strike"): (E, None),
    ("arm", "sit"): (E, None), ("arm", "lie"): (E, None),
    ("arm", "kneel"): (E, None), ("arm", "walk"): (S, None),
    ("arm", "strike"): (E, None),
    ("lie_beside", "sit"): (S, None), ("lie_beside", "face_away"): (S, None),
    ("lie_beside", "kneel"): (E, None), ("lie_beside", "stand"): (E, None),
    ("lie_beside", "walk"): (E, None),
}
_bad = [(k, br.rule(*k), v) for k, v in APPROVED.items()
        if (br.rule(*k)["effect"], br.rule(*k)["variant"]) != v]
check(f"T1. every approved cell ({len(APPROVED)}) through rule()", not _bad)
if _bad:
    print(f"   mismatches: {_bad}")
# walk-together law 1: BOTH walking holds (arm, hold_hands) walk on; the
# strike still ends every one of them.
_always = [(v, c) for v in br.BIND_VERBS if v not in ("arm", "hold_hands")
           for c in ("strike", "walk", "leave")
           if br.rule(v, c)["effect"] != E]
check("T2. a strike, a walk off and leaving end every hold but "
      "the walking holds' walk (arm, hold_hands)", not _always
      and br.rule("arm", "strike")["effect"] == E
      and br.rule("hold_hands", "strike")["effect"] == E
      and br.rule("hold_hands", "leave")["effect"] == S)
_grid = [(v, c) for v in br.BIND_VERBS for c in br.CHANGES
         if br.rule(v, c)["effect"] not in br.EFFECTS]
check(f"T3. the whole grid ({len(br.BIND_VERBS)}x{len(br.CHANGES)}) "
      "answers a known effect", not _grid)
check("T4. the one blocked cell: arm-in-arm, turning away",
      [(v, c) for v in br.BIND_VERBS for c in br.CHANGES
       if br.rule(v, c)["effect"] == X] == [("arm", "face_away")])
check("T5. a hug (no row) and nothing held answer solo",
      br.rule("hug", "sit") == {"effect": S, "variant": None})

# ===========================================================================
# I. Intimacy in the rule.
# ===========================================================================
_posture_ends = [(v, c) for v in br.BIND_VERBS if v != "arm"
                 for c in br.POSTURE_CHANGES
                 if br.rule(v, c, nature="intimate")["effect"] == E]
check("I1. an intimate hold is never ended by a posture change",
      not _posture_ends)
check("I2. ...but a walk, a strike, leaving and a station still end it",
      all(br.rule("kiss", c, nature="coupling")["effect"] == E
          for c in ("walk", "strike", "leave", "use_station")))
check("I3. an intimate kiss turned away holds (solo, no variant)",
      br.rule("kiss", "face_away", nature="intimate")
      == {"effect": S, "variant": None})

# ===========================================================================
# The stage: the player's keep room, souls of both sexes, furnishings.
# ===========================================================================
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
PLAYER_GENDER = rows("MATCH (c:Character {id: $p}) RETURN c.gender",
                     {"p": pid})[0][0] or ""


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 18 * 365 \
            and (_today - dob).days <= 40 * 365
    except Exception:
        return False


def _query_grown_adults():
    _rows_all = [r for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "AND c.pregnant_due IS NULL "
        "RETURN c.id, c.name, c.dob, c.gender ORDER BY c.id")
        if _grown(r[2])]
    return (
        [r for r in _rows_all if r[3] == "Male"],
        [r for r in _rows_all if r[3] == "Female"],
    )


_men, _women = _query_grown_adults()
if len(_men) < 3 or len(_women) < 2:
    # An unplayed world may have too few non-placeholder grown adults aged 18-40;
    # mint deterministic adult residents on the probe's world copy (Kuzu law 10).
    import datetime as _dt
    from db import placeholder_generator as _pg
    _adult_dob = _today - _dt.timedelta(days=26 * 365)
    for _cid, _nm, _gn in (
        ("ch_bind_probe_m1", "Edgar of the Hall", "Male"),
        ("ch_bind_probe_m2", "Leofric of the Hall", "Male"),
        ("ch_bind_probe_m3", "Godwin of the Hall", "Male"),
        ("ch_bind_probe_f1", "Aelfgifu of the Hall", "Female"),
        ("ch_bind_probe_f2", "Matilda of the Hall", "Female"),
    ):
        if not rows("MATCH (c:Character {id: $i}) RETURN c.id", {"i": _cid}):
            _pg.insert_placeholder_char(
                conn, _cid, _nm, _adult_dob, _gn,
                is_noble=False, roles=["Resident"],
            )
        conn.execute(
            "MATCH (c:Character {id: $i}) "
            "SET c.is_placeholder = false, c.home_id = $f",
            {"i": _cid, "f": fort_id},
        )
        move_engine._write_both(_cid, ROOM)
    _men, _women = _query_grown_adults()

M1, F1, M2 = _men[0], _women[0], _men[1]
_opp = (_women if PLAYER_GENDER == "Male" else _men)
# A: a soul of the other sex to the lord (distinct from the three above).
A_row = next(r for r in _opp if r[0] not in (M1[0], F1[0], M2[0]))
for _r in (M1, F1, M2, A_row):
    move_engine._write_both(_r[0], ROOM)
for _c in (M1[0], F1[0], M2[0], A_row[0], pid):
    pose_book.release(conn, _c)


def _mk(asset_id, name, x):
    probe_fixtures.create_cypher(conn,
        "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $x, local_y: 0.0, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": asset_id, "n": name, "x": x, "b": json.dumps({"yaw": 0.0})})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
                 "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": asset_id})
    return {"id": asset_id, "name": name}


BED = _mk("loc_bindprobe_bed", "Probe Bed", 1.0)
BENCH = _mk("loc_bindprobe_bench", "Probe Bench", 2.0)
CHAIR = _mk("loc_bindprobe_chair", "Probe Chair", 3.0)
HEARTH = _mk("loc_bindprobe_hearth", "Probe Hearth", 4.0)

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(r):
    return by_id.get(r[0]) or {"id": r[0], "name": r[1], "roles": [],
                               "role_desc": "someone"}


nM1, nF1, nM2, nA = _npc(M1), _npc(F1), _npc(M2), _npc(A_row)
NPCS = [nA, nM1, nF1, nM2]
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS
Aid, M1id, F1id, M2id = nA["id"], nM1["id"], nF1["id"], nM2["id"]


# ---------------------------------------------------------------------------
# The fake LLM (handshake_probe's), and the conception spy.
# ---------------------------------------------------------------------------
class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class BadRequestError(Exception):
    """Named like the OpenAI client's 400 (deed_channel_probe's): a server
    that refuses the schema, so the turn rides the json_object fallback."""


class _Fake:
    def __init__(self, *replies, refuse_schema=False):
        self.calls = []
        self.replies = list(replies)
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                if refuse_schema and (kw.get("response_format") or {}).get(
                        "type") == "json_schema":
                    raise BadRequestError("failed to parse grammar")
                r = (outer.replies.pop(0) if len(outer.replies) > 1
                     else outer.replies[0])
                return _Resp(r if isinstance(r, str) else json.dumps(r))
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


_conceive = []
_orig_ac = lc.attempt_conception


def _spy_ac(*a, **kw):
    _conceive.append((a, kw))
    return None


lc.attempt_conception = _spy_ac


def now():
    return de.now_abs(conn)


def reset(members=(Aid,)):
    ie.clear_held_poses()
    for _c in (Aid, M1id, F1id, M2id):
        ie._notes.pop(_c, None)
    for _c in (Aid, M1id, F1id, M2id, pid):
        pose_book.release(conn, _c)
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [(player["name"], "Come here.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.intimacy_begun_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None
    _conceive.clear()


def bind(verb, a, b, nature="tender"):
    ie.begin_pose(conn, verb, [a, b], now(), main.character_locations)
    if nature != "tender":
        ie.set_pose_nature(a, nature)


def pa(actor, act, target=None, slot=None, check_bind=True):
    return act_engine.perform_act(conn, actor, act, target=target,
                                  in_parley=True, source="bracket",
                                  slot=slot, bind_check=check_bind)


def tokens(toks):
    out = {}
    res = main._execute_player_tokens(conn, player, NPCS, toks, now(),
                                      out=out)
    return res, out


def turn(fake, winner):
    return parley_turn.resolve_turn(
        main, conn, fake, player, NPCS, NPC_DICT, ALL, winner,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Well?", trade_side_effects=False,
        full_brackets=True, sniff_acts=False, tag="probe")


def truth(cid):
    return body_truth.body_truth(conn, cid, is_player=(cid == pid)) or {}


def station(cid):
    return (pose_book.get(conn, cid, now()) or {}).get("station")


def pose(cid):
    return ie.pose_of(cid) or {}


# ===========================================================================
# S. The server enforcement.
# ===========================================================================
# S1. embrace + sit (the player's token): she comes onto his LAP.
reset()
bind("embrace", pid, Aid)
(_b, _e, _act, _r, _pc, _v, _l), _o = tokens(
    [{"verb": "sit", "target_id": CHAIR["id"]}])
_ta = truth(Aid)
check("S1. embrace + sit: the sitter takes the chair",
      station(pid) == CHAIR["id"] and (_act or {}).get("ok"))
check("S1b. ...the partner is on his lap: variant lap_sideways, on = him, "
      "no station of her own",
      pose(Aid).get("variant") == "lap_sideways" and pose(Aid).get("on") == pid
      and station(Aid) is None)
check("S1c. ...body_truth reports her seated on him (posture, variant, on, "
      "role)", _ta.get("posture") == "seat" and _ta.get("on") == pid
      and _ta.get("variant") == "lap_sideways"
      and _ta.get("bind_role") == "on_lap"
      and ((_ta.get("bind") or {}).get("partner") or {}).get("cid") == pid)
check("S1d. ...a deed line and a pose_engaged block on the wire",
      bool(_o["deeds"]) and (_o.get("pose_engaged") or {}).get("variant")
      == "lap_sideways")

# S1e-g. LAP VARIANTS through the face act (the one on the lap turns). The
# hold is TENDER here, and lap_facing is an intimate-only shape (NATURE_MIN):
# a turn never takes a hold above its nature, so facing the sitter is
# refused (the body stays sideways); the full turning is an INTIMATE hold's.
_f1 = bg.face(conn, nA, "toward", now_min=now())
_v_face = pose(Aid).get("variant")
bg.face(conn, nA, "away", now_min=now())
_v_side = pose(Aid).get("variant")
bg.face(conn, nA, "away", now_min=now())
_v_away = pose(Aid).get("variant")
check("L1. TENDER lap: face toward stays lap_sideways (lap_facing is above "
      "the hold), away -> lap_away -> lap_away; the lap holds throughout",
      _v_face == "lap_sideways" and _v_side == "lap_away"
      and _v_away == "lap_away" and pose(Aid).get("on") == pid
      and pose(pid).get("verb") == "embrace",
      {"toward": _v_face, "away1": _v_side, "away2": _v_away,
       "pose_A": pose(Aid)})
bg.face(conn, nA, "toward", now_min=now())
_v_t1 = pose(Aid).get("variant")
bg.face(conn, nA, "toward", now_min=now())
check("L2. ...toward from away comes back to sideways, and no further "
      "while tender",
      _v_t1 == "lap_sideways" and pose(Aid).get("variant") == "lap_sideways",
      {"after_first": _v_t1, "after_second": pose(Aid).get("variant")})
ie.set_pose_nature(pid, "intimate")
bg.face(conn, nA, "toward", now_min=now())
_v_face = pose(Aid).get("variant")
bg.face(conn, nA, "away", now_min=now())
_v_side = pose(Aid).get("variant")
bg.face(conn, nA, "away", now_min=now())
_v_away = pose(Aid).get("variant")
check("L3. INTIMATE lap: face toward -> lap_facing, away -> lap_sideways, "
      "away -> lap_away; the lap holds throughout",
      _v_face == "lap_facing" and _v_side == "lap_sideways"
      and _v_away == "lap_away" and pose(Aid).get("on") == pid
      and pose(pid).get("verb") == "embrace",
      {"toward": _v_face, "away1": _v_side, "away2": _v_away,
       "pose_A": pose(Aid)})
bg.face(conn, nA, "toward", now_min=now())
check("L4. ...and toward from away comes back to sideways",
      pose(Aid).get("variant") == "lap_sideways", pose(Aid))

# S2. embrace + lie (an NPC's structured act): both on the bed's places.
reset()
bind("embrace", Aid, pid)
_m = deed_menu.build_deed_menu(conn, nA, ALL, None,
                               locations=main.character_locations)
_bed_alias = deed_menu.alias_for(_m, f"{BED['id']}:a")
_t2 = turn(_Fake(structured(acts=[{"verb": "lie", "target": _bed_alias}])),
           nA)
check("S2. embrace + lie (her act): she lies on :a, he on the other place",
      station(Aid) == f"{BED['id']}:a" and station(pid) == f"{BED['id']}:b"
      and pose(pid).get("variant") == "lying"
      and pose(pid).get("verb") == "embrace")
check("S2b. ...the turn carries the deed and the engaged hold",
      any(d.get("who") == Aid for d in _t2.get("deeds") or [])
      and (_t2.get("pose_engaged") or {}).get("variant") == "lying")

# S3. embrace + kneel: SOLO, the kneeler at the other's waist.
reset()
bind("embrace", Aid, pid)
_r3 = pa(nA, "kneel")
check("S3. embrace + kneel: solo — she kneels, he stands, variant waist",
      _r3.get("ok") and (pose_book.get(conn, Aid, now()) or {}).get("verb")
      == "kneel" and pose(pid).get("variant") == "waist"
      and pose(pid).get("variant_by") == Aid
      and (_r3.get("bind") or {}).get("effect") == "solo")

# S4. dance + sit (/api/act, the right-click): the dance ends.
reset()
bind("dance", pid, Aid)
_r4 = act_engine.post_act(act_engine.ActRequest(act="sit",
                                                target_id=CHAIR["id"]))
check("S4. dance + sit (/api/act): he sits, the dance ENDS",
      _r4.get("ok") and pose(pid) == {} and pose(Aid) == {}
      and ((_r4.get("bind") or {}).get("effect") == "ends")
      and ((_r4.get("bind") or {}).get("pose_broken") or {}).get("verb")
      == "dance")

# S5. hold_hands + kneel: solo.
reset()
bind("hold_hands", pid, Aid)
tokens([{"verb": "kneel"}])
check("S5. hold_hands + kneel: solo — he kneels, the hands stay joined",
      pose(pid).get("verb") == "hold_hands"
      and (pose_book.get(conn, pid, now()) or {}).get("verb") == "kneel"
      and (pose_book.get(conn, Aid, now()) or {}).get("verb") != "kneel")

# S6. lie_beside + stand: ends.
reset()
pa(nA, "lie", BED, "a", check_bind=False)
pa(player, "lie", BED, "b", check_bind=False)
bind("lie_beside", pid, Aid)
tokens([{"verb": "stand"}])
check("S6. lie_beside + stand: the hold ENDS",
      pose(pid) == {} and pose(Aid) == {})

# S7. an INTIMATE kneel never ends: kiss (intimate) + kneel alone -> solo.
reset()
bind("dance", pid, Aid, nature="intimate")
tokens([{"verb": "sit", "target_id": CHAIR["id"]}])
check("S7. an intimate dance survives a sit (ends -> solo)",
      pose(pid).get("verb") == "dance" and pose(pid).get("nature")
      == "intimate")
tokens([{"verb": "face", "do": "away", "target_cid": Aid}])
check("S7b. ...and a turn away (solo, the table's spin)",
      pose(pid).get("verb") == "dance")

# S8. a strike ends a bind — the player's blow (his own hold and hers).
reset(members=(Aid, M1id))
bind("embrace", pid, Aid)
bind("kiss", M1id, F1id)
(_b8, *_x8), _o8 = tokens([{"verb": "slap", "target_cid": M1id}])
check("S8. the lord's blow ends his own embrace AND the struck soul's kiss",
      pose(pid) == {} and pose(Aid) == {} and pose(M1id) == {}
      and pose(F1id) == {})
# ...and an NPC's blow (her structured strike) ends hers.
reset(members=(Aid,))
bind("embrace", Aid, M2id)
turn(_Fake(structured(acts=[{"verb": "strike", "target": "c0",
                             "do": "slap"}])), nA)
check("S8b. an NPC's strike ends her own hold", pose(Aid) == {}
      and pose(M2id) == {})

# S9. a blocked change is refused: arm-in-arm, turning away.
reset()
ie._notes.setdefault(Aid, {})["follow"] = {"abreast": True, "t_cid": pid}
_r9 = bg.face(conn, nA, "away", now_min=now())
(_b9, _e9, _a9, _rr9, _pc9, _v9, _l9), _o9 = tokens(
    [{"verb": "face", "do": "away", "target_cid": Aid}])
check("S9. arm-in-arm + turn away is BLOCKED (her act and his token)",
      _r9.get("ok") is False and _r9.get("refused") is True
      and any(v.get("verb") == "face" and v.get("outcome") == "impossible"
              for v in _v9)
      and pose(Aid).get("verb") == "arm")
_m9 = deed_menu.build_deed_menu(conn, nA, ALL, None,
                                locations=main.character_locations)
_face9 = next((a for a in deed_menu.act_variants(_m9)
               if a["properties"]["verb"].get("const") == "face"), None)
check("S9b. ...and the grammar does not offer her the blocked turn",
      _face9 is not None
      and _face9["properties"]["do"]["enum"] == ["toward"])
ie._notes.pop(Aid, None)

# S10. walking off ends a hold (an NPC's withdraw); arm-in-arm walks on.
reset()
bind("hold_hands", Aid, pid)
# THE VERB FENCE (2026-11-10): `withdraw` is not on the grammar's menu (user
# 10-07), so under json_schema the server drops it as the fence always would
# have; the parser still reads a stray one on the json_object FALLBACK, which
# is the lane these two turns ride (refuse_schema).
turn(_Fake(structured(acts=[{"verb": "withdraw"}]), refuse_schema=True), nA)
# CHANGED BY walk-together law 1 (P1): hand in hand is a walking hold, so her
# withdraw no longer ends it on the spot (it used to). A walk APART still
# ends it - idle_engine._advance_poses breaks it when the pair part rooms
# (walking_hold_probe C2) - and a stationary hold's withdraw still ends it
# (S10c below).
check("S10. her withdraw (walking off) leaves the hands held (a walking hold)",
      pose(Aid).get("verb") == "hold_hands")
check("S10b. arm-in-arm + walk is the hold itself (solo)",
      br.rule("arm", "walk")["effect"] == "solo")
reset()
bind("embrace", Aid, pid)
turn(_Fake(structured(acts=[{"verb": "withdraw"}]), refuse_schema=True), nA)
check("S10c. a STATIONARY hold (embrace) still ends on her withdraw",
      pose(Aid) == {} and pose(pid) == {})

# ===========================================================================
# F. The face act, outside a bind and inside.
# ===========================================================================
reset()
(_bf, _ef, _af, _rf, _pcf, _vf, _lf), _of = tokens(
    [{"verb": "face", "do": "away", "target_cid": Aid}])
_tf = truth(pid)
check("F1. outside a bind the body just turns: facing away from her, "
      "a deed line, no hold", _tf.get("facing") == "away"
      and _tf.get("facing_to") == Aid and pose(pid) == {}
      and any(v.get("verb") == "face" and v.get("outcome") == "done"
              for v in _vf) and _of["deeds"])
bind("kiss", pid, Aid)
turn(_Fake(structured(acts=[{"verb": "face", "do": "away",
                             "target": "c0"}])), nA)
check("F2. inside a tender kiss, her turn away (NPC act) ENDS it",
      pose(pid) == {} and truth(Aid).get("facing") == "away")
reset()
bind("embrace", pid, Aid)
tokens([{"verb": "face", "do": "away"}])
check("F3. inside an embrace his turn away is solo: from_behind, by him",
      pose(Aid).get("variant") == "from_behind"
      and pose(Aid).get("variant_by") == pid
      and truth(pid).get("bind_role") == "held_from_behind"
      and truth(Aid).get("bind_role") == "holding_from_behind")

# ===========================================================================
# H. The shift: each context's positions, and a refused one.
# ===========================================================================
reset()
bind("embrace", pid, Aid)
check("H1. standing embrace: front | behind | away | beside (a tender hold "
      "may take all four; 'facing' stays an alias of front)",
      bg.shift_options(conn, pid) == ["front", "behind", "away", "beside"],
      bg.shift_options(conn, pid))
_rh = bg.shift(conn, player, "behind")
check("H1b. ...shift behind -> from_behind: the mover steps behind and HOLDS "
      "(variant_by = her, moved_by = him)",
      _rh.get("ok") and pose(pid).get("variant") == "from_behind"
      and pose(pid).get("variant_by") == Aid
      and pose(pid).get("moved_by") == pid,
      {"result": _rh.get("ok"), "pose": pose(pid)})
_rh = bg.shift(conn, player, "away")
check("H1c. ...shift away -> from_behind the other way: the mover turns "
      "their back and IS held (variant_by = him)",
      _rh.get("ok") and pose(pid).get("variant") == "from_behind"
      and pose(pid).get("variant_by") == pid
      and truth(pid).get("bind_role") == "held_from_behind"
      and truth(Aid).get("bind_role") == "holding_from_behind",
      {"result": _rh.get("ok"), "pose": pose(pid),
       "roles": (truth(pid).get("bind_role"), truth(Aid).get("bind_role"))})
_rh = bg.shift(conn, player, "beside")
check("H1d. ...shift beside -> side (an arm about the waist), still the "
      "standing context",
      _rh.get("ok") and pose(pid).get("variant") == "side"
      and bg.shift_context_now(conn, pid) == "standing"
      and bg.shift_options(conn, pid)
      == ["front", "behind", "away", "beside"],
      {"result": _rh.get("ok"), "pose": pose(pid),
       "ctx": bg.shift_context_now(conn, pid)})
_rh = bg.shift(conn, player, "facing")
check("H1e. ...the old 'facing' do is the alias of front: the shape clears",
      _rh.get("ok") and not pose(pid).get("variant")
      and not pose(pid).get("moved_by"), {"result": _rh.get("ok"),
                                          "pose": pose(pid)})
_rbad = bg.shift(conn, player, "on")
check("H2. an invalid shift is refused (no 'on' standing), the hold "
      "unchanged",
      _rbad.get("ok") is False and _rbad.get("refusal") == "no_shift"
      and not pose(pid).get("variant"),
      {"result": _rbad.get("refusal"), "pose": pose(pid)})
tokens([{"verb": "sit", "target_id": CHAIR["id"]}])
check("H3. on a lap, TENDER: sideways | away (lap_facing is an intimate "
      "shape, hidden)",
      bg.shift_options(conn, Aid) == ["sideways", "away"],
      bg.shift_options(conn, Aid))
_rl = bg.shift(conn, nA, "facing")
check("H3b. ...shift facing in a tender hold is refused 'nature', the lap "
      "stays sideways",
      _rl.get("refused") is True and _rl.get("refusal") == "nature"
      and pose(Aid).get("variant") == "lap_sideways",
      {"refusal": _rl.get("refusal"), "pose": pose(Aid)})
ie.set_pose_nature(pid, "intimate")
check("H3c. ...an INTIMATE lap offers sideways | facing | away",
      bg.shift_options(conn, Aid) == ["sideways", "facing", "away"],
      bg.shift_options(conn, Aid))
bg.shift(conn, nA, "facing")
check("H3d. ...shift facing -> lap_facing, the lap holds",
      pose(Aid).get("variant") == "lap_facing" and pose(Aid).get("on") == pid,
      pose(Aid))
reset()
pa(nA, "lie", BED, "a", check_bind=False)
pa(player, "lie", BED, "b", check_bind=False)
bind("lie_beside", pid, Aid)
_barred_h = ce.romance_barred(conn, pid, Aid)
check("H4. lying, TENDER: beside | behind | front (spoon either way; on and "
      "under are intimate shapes, hidden) - and only beside where the "
      "minor fence bars the pair",
      bg.shift_options(conn, pid)
      == (["beside"] if _barred_h else ["beside", "behind", "front"]),
      {"options": bg.shift_options(conn, pid), "barred": _barred_h})
(_bh, _eh, _ah, _rh4, _pch, _vh, _lh), _oh = tokens(
    [{"verb": "shift", "do": "on"}])
check("H4a. ...his shift token 'on' in a tender hold is refused (nature): "
      "an impossible verdict, no on_top",
      pose(pid).get("variant") != "on_top"
      and any(v.get("verb") == "shift" and v.get("outcome") == "impossible"
              for v in _vh), {"pose": pose(pid), "verdicts": _vh})
ie.set_pose_nature(pid, "intimate")
(_bh, _eh, _ah, _rh4, _pch, _vh, _lh), _oh = tokens(
    [{"verb": "shift", "do": "on"}])
if _barred_h:
    check("H4b. ...(the fence bars this pair) an intimate 'on' is refused "
          "'minor': no on_top",
          pose(pid).get("variant") != "on_top", pose(pid))
else:
    check("H4b. ...an INTIMATE hold: his shift token 'on' -> on_top by him; "
          "her role beneath",
          pose(pid).get("variant") == "on_top"
          and pose(pid).get("variant_by") == pid
          and truth(Aid).get("bind_role") == "beneath",
          {"pose": pose(pid), "role": truth(Aid).get("bind_role")})
reset()
bind("kiss", pid, Aid)
tokens([{"verb": "kneel"}])
check("H5. kiss + kneel: both kneel (variant kneeling)",
      pose(pid).get("variant") == "kneeling"
      and (pose_book.get(conn, Aid, now()) or {}).get("verb") == "kneel",
      {"pose": pose(pid), "book": pose_book.get(conn, Aid, now())})
check("H5b. kneeling, TENDER: facing only (forward and behind are "
      "kneeling_forward, an intimate shape)",
      bg.shift_options(conn, pid) == ["facing"],
      bg.shift_options(conn, pid))
_m5 = deed_menu.build_deed_menu(conn, nA, ALL, None,
                                locations=main.character_locations)
turn(_Fake(structured(acts=[{"verb": "shift", "do": "forward"}])), nA)
check("H5b2. ...her shift act 'forward' in a tender kiss is refused: the "
      "kneeling stays",
      pose(pid).get("variant") == "kneeling", pose(pid))
ie.set_pose_nature(pid, "intimate")
turn(_Fake(structured(acts=[{"verb": "shift", "do": "forward"}])), nA)
check("H5c. ...an INTIMATE kiss: her shift act 'forward' -> kneeling_forward "
      "by her; he is behind",
      pose(pid).get("variant") == "kneeling_forward"
      and pose(pid).get("variant_by") == Aid
      and pose(pid).get("moved_by") == Aid
      and truth(pid).get("bind_role") == "kneeling_behind",
      {"pose": pose(pid), "role": truth(pid).get("bind_role")})
bg.face(conn, nA, "toward", now_min=now())
check("H5d. ...and her face toward maps back to kneeling (facing)",
      pose(pid).get("variant") == "kneeling", pose(pid))
_rb = bg.shift(conn, nA, "behind")
check("H5e. ...her shift behind: she kneels close behind HIM - kneeling_"
      "forward with variant_by = him (the partner), moved_by = her",
      _rb.get("ok") and pose(pid).get("variant") == "kneeling_forward"
      and pose(pid).get("variant_by") == pid
      and pose(pid).get("moved_by") == Aid
      and truth(pid).get("bind_role") == "kneeling_forward"
      and truth(Aid).get("bind_role") == "kneeling_behind",
      {"result": _rb.get("ok"), "pose": pose(pid),
       "roles": (truth(pid).get("bind_role"), truth(Aid).get("bind_role"))})
bg.face(conn, nA, "toward", now_min=now())
_sh_t = next((a for a in deed_menu.act_variants(_m5)
              if a["properties"]["verb"].get("const") == "shift"), None)
check("H6. the grammar offers `shift` with exactly the context's dos "
      "(tender: facing only)",
      _sh_t is not None
      and _sh_t["properties"]["do"]["enum"] == ["facing"],
      (_sh_t or {}).get("properties", {}).get("do"))
_m5i = deed_menu.build_deed_menu(conn, nA, ALL, None,
                                 locations=main.character_locations)
_sh_i = next((a for a in deed_menu.act_variants(_m5i)
              if a["properties"]["verb"].get("const") == "shift"), None)
check("H6b. ...and an INTIMATE kneeling hold: facing | forward | behind",
      _sh_i is not None
      and _sh_i["properties"]["do"]["enum"]
      == ["facing", "forward", "behind"],
      (_sh_i or {}).get("properties", {}).get("do"))
check("H7. VARIANTS is data: every context's positions from the table "
      "(do, variant, by)",
      {k: [d for d, _v, _b in rows_] for k, rows_ in br.VARIANTS.items()}
      == {"lap": ["sideways", "facing", "away"],
          "lying": ["beside", "behind", "front", "on", "under"],
          "standing": ["front", "behind", "away", "beside"],
          "kneeling": ["facing", "forward", "behind"]}
      and br.VARIANTS == {
          "lap": [("sideways", "lap_sideways", "mover"),
                  ("facing", "lap_facing", "mover"),
                  ("away", "lap_away", "mover")],
          "lying": [("beside", "lying", "mover"),
                    ("behind", "spoon", "partner"),
                    ("front", "spoon", "mover"),
                    ("on", "on_top", "mover"),
                    ("under", "underneath", "mover")],
          "standing": [("front", None, "mover"),
                       ("behind", "from_behind", "partner"),
                       ("away", "from_behind", "mover"),
                       ("beside", "side", "mover")],
          "kneeling": [("facing", "kneeling", "mover"),
                       ("forward", "kneeling_forward", "mover"),
                       ("behind", "kneeling_forward", "partner")]},
      br.VARIANTS)

# ===========================================================================
# A. Astride only while intimate.
# ===========================================================================
reset()
pa(nA, "lie", BED, "a", check_bind=False)
pa(player, "lie", BED, "b", check_bind=False)
bind("embrace", pid, Aid, nature="intimate")
_ra = pa(player, "sit", BED)
check("A1. intimate, she lies, he sits: ASTRIDE — no furnishing claimed",
      _ra.get("ok") and pose(pid).get("variant") == "astride"
      and pose(pid).get("on") == Aid
      and not station(pid)
      and not truth(pid).get("station_id")
      and truth(pid).get("posture") == "seat"
      and truth(pid).get("on") == Aid
      and truth(Aid).get("bind_role") == "beneath")
reset()
pa(nA, "lie", BED, "a", check_bind=False)
pa(player, "lie", BED, "b", check_bind=False)
bind("embrace", pid, Aid)
_rt = pa(player, "sit", BED)
check("A2. tender: he sits up on the bed beside her (solo, no astride)",
      _rt.get("ok") and pose(pid).get("variant") is None
      and pose(pid).get("on") is None
      and (pose_book.get(conn, pid, now()) or {}).get("verb") == "sit"
      and pose(pid).get("verb") == "embrace")

# ===========================================================================
# K. Kneeling before the seated, formed in either order (intimate).
# ===========================================================================
reset()
pa(nA, "sit", CHAIR, check_bind=False)
bind("embrace", pid, Aid, nature="intimate")
tokens([{"verb": "kneel"}])
check("K1. she sits, then he kneels: kneel_before_seated, by him",
      pose(pid).get("variant") == "kneel_before_seated"
      and pose(pid).get("variant_by") == pid
      and station(Aid) == CHAIR["id"]
      and truth(pid).get("bind_role") == "kneeling_before"
      and truth(Aid).get("bind_role") == "seated")
reset()
bind("embrace", pid, Aid, nature="intimate")
tokens([{"verb": "kneel"}])
_k_stand = pose(pid).get("variant")
pa(nA, "sit", CHAIR)
check("K2. he kneels first (kneel_before_standing), then she sits: "
      "kneel_before_seated, HIS",
      _k_stand == "kneel_before_standing"
      and pose(pid).get("variant") == "kneel_before_seated"
      and pose(pid).get("variant_by") == pid
      and station(Aid) == CHAIR["id"])
_k2_nature = pose(pid).get("nature")
_k2_rolls = len(_conceive)
reset()
bind("embrace", pid, Aid)
tokens([{"verb": "kneel"}])
check("K3. tender: a kneel stays the table's waist",
      pose(pid).get("variant") == "waist")
check("K4. the pair poses never make a coupling nor roll: the hold stays "
      "intimate", _k2_nature == "intimate" and _k2_rolls == 0)

# ===========================================================================
# N. Nature transitions.
# ===========================================================================
reset()
bind("kiss", pid, Aid)
_n0 = pose(pid).get("nature")
_s1 = hs.settle(conn, "be_intimate", player, nA, True, now(),
                locations=main.character_locations, player_id=pid,
                rolled=main.bed_rolled_with, begun=main.intimacy_begun_with)
_n1 = pose(pid).get("nature")
pa(nA, "lie", BED, "a", check_bind=False)
_s2 = hs.settle(conn, "lie_together", player, nA, True, now(),
                locations=main.character_locations, player_id=pid,
                rolled=main.bed_rolled_with)
_n2 = pose(pid).get("nature")
hs.settle(conn, "be_intimate", nA, player, True, now(),
          locations=main.character_locations, player_id=pid,
          rolled=main.bed_rolled_with, begun=main.intimacy_begun_with)
_n3 = pose(pid).get("nature")
check("N1. tender -> be_intimate keeps the kiss, intimate -> lie_together "
      "coupling -> be_intimate never downgrades",
      _n0 == "tender" and _n1 == "intimate" and pose(pid).get("verb") == "kiss"
      and _n2 == "coupling" and _n3 == "coupling" and _s2.get("done")
      and not _conceive)
check("N2. body_truth and the body carry the nature",
      truth(pid).get("nature") == "coupling"
      and (truth(Aid).get("bind") or {}).get("nature") == "coupling")

# ===========================================================================
# C. The coupling's end.
# ===========================================================================
# C1/C2. NPC <-> NPC: the man's withdraw, then (a new talk) his finish.
reset(members=(M1id, F1id))
bind("embrace", M1id, F1id, nature="coupling")
turn(_Fake(structured(acts=[{"verb": "let_go", "finish": "withdraw"}])), nM1)
check("C1. his WITHDRAW rolls once at the reduced factor (seeded apart)",
      len(_conceive) == 1
      and abs(_conceive[0][0][4] - lc.CONSUMMATION_P
              * lc.WITHDRAW_CONCEPTION_FACTOR) < 1e-9
      and str(_conceive[0][0][5]).endswith("|withdraw")
      and pose(M1id) == {})
reset(members=(M1id, F1id))
bind("embrace", M1id, F1id, nature="coupling")
turn(_Fake(structured(acts=[{"verb": "let_go", "finish": "finish"}])), nM1)
check("C2. his FINISH rolls once at full probability",
      len(_conceive) == 1
      and abs(_conceive[0][0][4] - lc.CONSUMMATION_P) < 1e-9
      and not str(_conceive[0][0][5]).endswith("|withdraw"))
reset(members=(M1id, F1id))
bind("embrace", M1id, F1id, nature="coupling")
# (The verb fence: HER grammar's let_go has no `finish` key, so under
# json_schema a let_go carrying one is no deed she was offered and is dropped;
# "whatever she asked" is the json_object fallback's case, the lane it rides.)
turn(_Fake(structured(acts=[{"verb": "let_go", "finish": "finish"}]),
           refuse_schema=True), nF1)
check("C3. HER ending counts as a withdraw (reduced factor), whatever "
      "she asked", len(_conceive) == 1
      and abs(_conceive[0][0][4] - lc.CONSUMMATION_P
              * lc.WITHDRAW_CONCEPTION_FACTOR) < 1e-9)
# C4. A strike rolls nothing.
reset(members=(M1id, F1id))
bind("embrace", M1id, F1id, nature="coupling")
turn(_Fake(structured(acts=[{"verb": "strike", "target": "c0",
                             "do": "slap"}])), nM1)
check("C4. a coupling broken by a blow rolls nothing",
      pose(M1id) == {} and not _conceive)
# C5. The parley closing is a finish.
reset()
bind("embrace", pid, Aid, nature="coupling")
main._clear_parley_state()
_man_p = PLAYER_GENDER == "Male"
check("C5. the parley closing ends a coupling as a FINISH: one roll at "
      "full, the lord first", len(_conceive) == 1
      and _conceive[0][0][1] == pid and _conceive[0][0][2] == Aid
      and abs(_conceive[0][0][4] - lc.PLAYER_ACT_P) < 1e-9
      and pose(pid) == {})
# C6. An intimate (not coupling) end never rolls; nor a tender one.
reset()
bind("embrace", pid, Aid, nature="intimate")
tokens([{"verb": "let_go", "finish": "finish"}])
bind("kiss", pid, Aid)
tokens([{"verb": "let_go"}])
check("C6. an intimate or tender let-go never rolls", not _conceive
      and pose(pid) == {})
# C7. Same-sex: never a roll (and attempt_conception refuses it anyway).
reset(members=(M1id, M2id))
bind("embrace", M1id, M2id, nature="coupling")
turn(_Fake(structured(acts=[{"verb": "let_go", "finish": "finish"}])), nM1)
check("C7. a same-sex coupling never reaches the dice", not _conceive)
check("C7b. ...and attempt_conception itself refuses a same-sex pair",
      _orig_ac(conn, M1id, M2id, now() // 1440, 1.0, "probe|samesex")
      is None)
# C8. The player's let-go: the man's choice, or (a woman) a withdraw.
reset()
bind("embrace", pid, Aid, nature="coupling")
tokens([{"verb": "let_go", "finish": "withdraw"}])
check(f"C8. the lord's withdraw ({PLAYER_GENDER}) rolls at the reduced "
      "factor", len(_conceive) == 1
      and abs(_conceive[0][0][4] - lc.PLAYER_ACT_P
              * lc.WITHDRAW_CONCEPTION_FACTOR) < 1e-9)

# ===========================================================================
# G. The grammar, and what the client reads.
# ===========================================================================
def _offer_to(menu, cid):
    """The offer variant whose targets include `cid` (bf1107c M1: the offer
    enum now splits by already-intimate / same-sex targets, so the FIRST
    offer variant may be the one for somebody else)."""
    _al = deed_menu.alias_for(menu, cid)
    return next(a for a in deed_menu.act_variants(menu)
                if a["properties"]["verb"].get("const") == "offer"
                and _al in (a["properties"].get("target") or {}).get("enum", []))


def _let_go_variant(npc, mode=None):
    m = deed_menu.build_deed_menu(conn, npc, ALL, None,
                                  locations=main.character_locations,
                                  intimacy_mode=mode)
    return next(a for a in deed_menu.act_variants(m)
                if a["properties"]["verb"].get("const") == "let_go"), m


reset(members=(M1id, F1id))
bind("embrace", M1id, F1id, nature="coupling")
_lg_m, _mm = _let_go_variant(nM1)
_lg_f, _mf = _let_go_variant(nF1)
check("G1. a coupling's MAN: let_go carries a REQUIRED finish "
      "(withdraw|finish)", "finish" in _lg_m["properties"]
      and "finish" in _lg_m.get("required", [])
      and _lg_m["properties"]["finish"]["enum"] == ["withdraw", "finish"])
check("G2. ...the woman's let_go carries none", "finish"
      not in _lg_f["properties"])
ie.set_pose_nature(M1id, "intimate")
_lg_i, _mi = _let_go_variant(nM1)
check("G3. an intimate (not coupling) hold: no finish",
      "finish" not in _lg_i["properties"])
_off_i = _offer_to(_mi, F1id)
ie.set_pose_nature(M1id, "tender")
# The intimate-scenes setting is pinned: the gate reads it
# (handshake.lie_together_open), and a probe must not read the machine's.
_, _mt = _let_go_variant(nM1, mode="play")
_off_t = _offer_to(_mt, F1id)
check("G4. play: lie_together is offered only while intimate",
      "intercourse" in _off_i["properties"]["what"]["enum"]
      and "intercourse" not in _off_t["properties"]["what"]["enum"])
_, _mtf = _let_go_variant(nM1, mode="fade")
_off_tf = _offer_to(_mtf, F1id)
check("G4b. fade: a tender hold opens lie_together too",
      "intercourse" in _off_tf["properties"]["what"]["enum"])
# The lord's finish choice, as a man and as a woman (the field the state
# strip reads: withdraw/finish buttons vs End).
_orig_g = PLAYER_GENDER
reset()
bind("embrace", pid, Aid, nature="coupling")
_choice = {}
for _g, _other in (("Male", "Female"), ("Female", "Male")):
    conn.execute("MATCH (c:Character {id: $p}) SET c.gender = $g",
                 {"p": pid, "g": _g})
    conn.execute("MATCH (c:Character {id: $a}) SET c.gender = $g",
                 {"a": Aid, "g": _other})
    _choice[_g] = bg.chooses_finish(conn, pid)
conn.execute("MATCH (c:Character {id: $p}) SET c.gender = $g",
             {"p": pid, "g": _orig_g})
conn.execute("MATCH (c:Character {id: $a}) SET c.gender = $g",
             {"a": Aid, "g": A_row[3]})
check("G5. a male lord chooses (withdraw/finish); a female lord ends",
      _choice == {"Male": True, "Female": False})
# ...and the room payload carries it (the state strip's buttons), with the
# hold's shape, nature, shift positions and the partner's sex.
reset()
pa(nA, "sit", CHAIR, check_bind=False)
bind("embrace", pid, Aid, nature="coupling")
tokens([{"verb": "kneel"}])
_room = main.get_room_details()
_pp = ((_room or {}).get("player") or {}).get("pair") or {}
_na = next((n for n in (_room or {}).get("npcs") or [] if n.get("id") == Aid),
           {})
check("G6. /api/room: the lord's pair carries nature, variant, finish "
      "choice, shift positions and the partner's sex; her pose her role",
      _pp.get("nature") == "coupling"
      and _pp.get("variant") == "kneel_before_seated"
      and _pp.get("finish_choice") is (PLAYER_GENDER == "Male")
      and isinstance(_pp.get("shift_dos"), list)
      and _pp.get("genders") == [A_row[3]]
      and (_na.get("pose") or {}).get("bind_role") == "seated"
      and (_na.get("pose_with") or {}).get("variant") == "kneel_before_seated")

# ===========================================================================
# P7 (bug inbox 20261120-224858, 230135): a kiss / embrace begun while BOTH
# lie at rest is a lying hold - on/under/front/beside are offered; a kiss
# with one standing is not; a standing embrace is still standing.
# ===========================================================================
check("P7a. kiss, no variant, both at rest -> lying, with the lying dos",
      br.shift_context("kiss", None, "rest", "rest") == "lying"
      and "on" in br.shift_dos("kiss", None, "rest", "rest", nature="intimate"),
      br.shift_dos("kiss", None, "rest", "rest", nature="intimate"))
check("P7b. embrace, no variant, both at rest -> lying",
      br.shift_context("embrace", None, "rest", "rest") == "lying")
check("P7c. one lies and one stands: not lying (kiss none, embrace standing-only)",
      br.shift_context("kiss", None, "rest", "stand") is None
      and br.shift_context("embrace", None, "rest", "stand") != "lying"
      and br.shift_context("embrace", None, "stand", "stand") == "standing")
_ts = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "game", "src", "core", "bindRules.ts"),
           encoding="utf-8").read()
check("P7d. bindRules.ts shiftContext carries the same both-at-rest rule",
      "(bindVerb === 'embrace' || bindVerb === 'kiss') && variant == null" in _ts
      and "moverPosture === 'rest' && partnerPosture === 'rest'" in _ts)

# ===========================================================================
# BA2. Seated and lying staging (bed-council BA2): the lap onto her own chair
# (rev_bed R12(3)), the born shapes, hands abed, the turn while lying.
# ===========================================================================
check("BA2-1. PAIR_POSES: a sit onto her full seat is HER lap, any nature",
      br.PAIR_POSES.get(("sit", "seat_full", False)) == ("lap_sideways", "partner")
      and br.PAIR_POSES.get(("sit", "seat_full", True)) == ("lap_sideways", "partner")
      and br.rule("embrace", "sit", partner_posture="seat_full")
      == {"effect": "solo", "variant": "lap_sideways", "by": "partner"}
      and br.rule("kiss", "sit", partner_posture="seat_shared")
      == {"effect": "solo", "variant": "beside", "by": "partner"})
check("BA2-1b. ...only for a close hold: a hand held (a child's, a friend's) "
      "or an arm is never a lap; hand in hand still sits beside",
      (br.rule("hold_hands", "sit", partner_posture="seat_full") or {}).get("variant")
      != "lap_sideways"
      and (br.rule("arm", "sit", partner_posture="seat_full") or {}).get("variant")
      != "lap_sideways"
      and (br.rule("arm", "sit", partner_posture="seat_shared") or {}).get("variant")
      != "beside"
      and br.rule("hold_hands", "sit", partner_posture="seat_shared")
      == {"effect": "solo", "variant": "beside", "by": "partner"}
      and br.rule("hold_hands", "sit", partner_posture="seat_full", intimate=True)
      == {"effect": "solo", "variant": "lap_sideways", "by": "partner"})
check("BA2-1c. kneeling up beside one who lies keeps the hold, no standing waist",
      br.rule("embrace", "kneel", partner_posture="rest").get("variant") is None)
reset()
pa(nA, "sit", CHAIR, check_bind=False)
bind("embrace", pid, Aid)
_rl = pa(player, "sit", CHAIR)
check("BA2-2. she sits on the chair, he sits on it: on HER lap (no refusal, she keeps it)",
      _rl.get("ok") and not _rl.get("refused")
      and pose(pid).get("variant") == "lap_sideways"
      and pose(pid).get("on") == Aid and pose(Aid).get("variant_by") == Aid
      and station(Aid) == CHAIR["id"] and not station(pid)
      and truth(Aid).get("bind_role") == "lap_host",
      (_rl.get("refused"), _rl.get("narration"), pose(pid), station(Aid)))
reset()
pa(nA, "sit", BENCH, "a", check_bind=False)
pa(player, "sit", BENCH, "b", check_bind=False)
bind("kiss", pid, Aid)
check("BA2-3. a kiss begun seated side by side on one bench is born 'beside'",
      pose(pid).get("variant") == "beside" and pose(Aid).get("variant") == "beside",
      pose(pid))
reset()
pa(nA, "lie", BED, "a", check_bind=False)
pa(player, "lie", BED, "b", check_bind=False)
bind("hold_hands", pid, Aid)
check("BA2-4. hands taken lying abed: born 'beside'; the lying shifts are offered",
      pose(pid).get("variant") == "beside"
      and br.shift_context("hold_hands", "beside", "rest", "rest") == "lying"
      and "behind" in br.shift_dos("hold_hands", "beside", "rest", "rest"),
      pose(pid))
check("BA2-5. turning away in each other's arms is the spoon (mover in front); back again",
      br.rule("embrace", "face_away", variant="lying")
      == {"effect": "solo", "variant": "spoon", "by": "mover"}
      and br.rule("kiss", "face_toward", variant="spoon")
      == {"effect": "solo", "variant": "lying", "by": "mover"}
      and br.rule("embrace", "face_away", variant="on_top")
      == {"effect": "solo", "variant": "on_top"})
reset()
pa(nA, "sit", CHAIR, check_bind=False)
pa(player, "sit", BENCH, "a", check_bind=False)
bind("kiss", pid, Aid)
check("BA2-6. two on two furnishings: no shared shape born",
      pose(pid).get("variant") is None, pose(pid))
reset()
pa(nA, "sit", BENCH, "c", check_bind=False)
bind("kiss", pid, Aid)
_rb7 = pa(player, "sit", BENCH)
check("BA2-7. sitting down beside her at a bench's end takes the place NEXT "
      "to her (b), not the first free one (a) - BA2 blocker 3",
      _rb7.get("ok") and station(pid) == BENCH["id"] + ":b"
      and station(Aid) == BENCH["id"] + ":c"
      and pose(pid).get("variant") == "beside",
      (station(pid), station(Aid), pose(pid)))

# ===========================================================================
# Y. The sync tripwire.
# ===========================================================================
check("Y1. bindRules.ts carries exactly bind_rules.mirror_data()",
      sync_check.check_bind_rules() == [])

# ---------------------------------------------------------------------------
lc.attempt_conception = _orig_ac
ie.clear_held_poses()
for _c in (Aid, M1id, F1id, M2id, pid):
    pose_book.release(conn, _c)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
