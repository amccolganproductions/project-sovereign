"""
Body-beat probe — a body's move inside the room reaches the TRANSCRIPT.

(2026-10-06.) A seat taken, a rising, a turn away or a step toward someone used
to reach the box as a gold deed line and go no further: `sess.history` — what
the next speaker READS — never said it had happened. The in-room twin of
main._threshold_beat. What this pins, through the real turn:

  N1  an NPC's structured `sit`: ONE stage line in session_history, once, after
      her own speech, asterisk-wrapped, filed under HER name (not "Narrator" —
      the last-speaker readers key on history[-1][0]); the deeds payload keeps
      its one entry and the count is unchanged by the record
  N2  a restated `sit` (she already holds the place): nothing moves, nothing is
      said — no deed, no line
  N3  `approach`: the deed that did not exist now does (done, naming the
      target), and its line lands in the record once
  N4  `sit` + `approach` in one turn: the seat outranks the step (the server's
      own stance rule), so one deed, one line
  N5  `sit` + `face`: two deeds, two lines, in the order they happened, each
      once
  N6  a let-go already rides her own line: its text appears ONCE in the whole
      transcript, never doubled by the new append
  N7  a background scene (no player): its history is left exactly as before
  N8  an `attempt` deed (the sensed-lie / intimidation line, for the box alone)
      is NOT filed in the record — the list is a whitelist, not a filter
  T1-5 the tender hand's HOW: an NPC's `touch` act with do = caress / peck /
      touch (or no `do`; `stroke` is folded into caress): the record line
      once, the actions entry carrying the verb; a romantic hand at a barred
      soul falls back to a touch
  P1  the PLAYER's sit / stand / kneel chips: the beat reaches the beats list
      (-> session_history) exactly once, and the box's deeds list gets no
      second line for it; a restated posture adds nothing; the bind gate's
      line is not filed twice

The LLM is a fake that returns canned structured turns. Runs on a COPY of the
world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe body_beat_probe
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
import parley_session  # noqa: E402
import parley_turn     # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import deed_menu, pose_book  # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import when as _when         # noqa: E402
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


def now():
    return de.now_abs(conn)


# ---------------------------------------------------------------------------
# The stage: the player's keep room, two grown souls and a bench.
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
            and (_today - dob).days >= 18 * 365 \
            and (_today - dob).days <= 40 * 365
    except Exception:
        return False


souls = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.pregnant_due IS NULL "
    "RETURN c.id, c.name, c.dob ORDER BY c.id")
    if _grown(r[2])][:2]
A, B = (s[0] for s in souls)
for _cid in (A, B):
    move_engine._write_both(_cid, ROOM)
for _cid in (A, B, pid):
    pose_book.release(conn, _cid)

BENCH = "loc_bodybeat_bench"
probe_fixtures.create_cypher(conn,
    "CREATE (a:LocationNode {id: $id, name: 'Probe Bench', type: "
    "'AssetPoint', x: 0.0, y: 0.0, elevation: 0.0, local_x: 1.0, "
    "local_y: 0.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
    "blob: $b})", {"id": BENCH, "b": json.dumps({"yaw": 0.0})})
conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
             "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": BENCH})

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid, nm):
    return by_id.get(cid) or {"id": cid, "name": nm, "roles": [],
                              "role_desc": "someone"}


nA, nB = _npc(A, souls[0][1]), _npc(B, souls[1][1])
NPCS = [nA, nB]
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS
PNAME = player["name"]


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
    def __init__(self, reply, refuse_schema=False):
        self.calls = []
        self.reply = reply
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                if refuse_schema and (kw.get("response_format") or {}).get(
                        "type") == "json_schema":
                    raise BadRequestError("failed to parse grammar")
                r = outer.reply
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=(), speech="Aye, my lord."):
    return {"thought": "t", "acts": list(acts), "speech": speech,
            "beat": "", "feelings": [], "mood": None, "voice": "normal",
            "leave_room": False, "order": None, "resolve": None,
            "order_response": None, "note_to_self": None,
            "stated_facts": {}, "change_clothing": None}


def reset():
    ie.clear_held_poses()
    for _c in (A, B):
        ie._notes.pop(_c, None)
    for _c in (A, B, pid):
        pose_book.release(conn, _c)
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, A}
    main.turns_since_last_speech = {A: 0}
    main.pending_join_requests = set()
    main.session_history = _when.Transcript()
    main.session_history.append((PNAME, "Come here."))
    main.witnessed_history = _when.WitnessBook()
    main.bed_rolled_with.clear()
    main.intimacy_begun_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None
    main.parley_stances.clear()
    main.parley_poses.clear()


def turn(reply, winner=nA, refuse_schema=False):
    return parley_turn.resolve_turn(
        main, conn, _Fake(reply, refuse_schema=refuse_schema), player, NPCS,
        NPC_DICT, ALL, winner,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Well?", trade_side_effects=False,
        full_brackets=True, sniff_acts=False, tag="probe")


_m = deed_menu.build_deed_menu(conn, nA, ALL, None,
                               locations=main.character_locations)
BENCH_AL = deed_menu.alias_for(_m, f"{BENCH}:a")
PLAYER_AL = deed_menu.alias_for(_m, pid)
check("0b. the bench is on A's menu (an alias, not the bare id)",
      BENCH_AL != f"{BENCH}:a" and bool(PLAYER_AL))

SIT = {"verb": "sit", "target": BENCH_AL}
APPROACH = {"verb": "approach", "target": PLAYER_AL}
FACE = {"verb": "face", "do": "away", "target": PLAYER_AL}


def stage_lines():
    """The bare stage lines in the record, as plain strings."""
    return [str(t) for _s, t in main.session_history
            if _when.is_stage_direction(str(t))]


def entries_with(text):
    return [(s, str(t)) for s, t in main.session_history if text in str(t)]


def done(t):
    return [d for d in (t or {}).get("deeds") or []
            if d.get("style") == "done"]


# ===========================================================================
# N1. A structured sit: one stage line, once, after her words, under her name.
# ===========================================================================
reset()
t1 = turn(structured(acts=[SIT]))
d1 = done(t1)
check("N1. her sit rides the box as ONE done deed (the wire's count is the "
      "act's own)", len(d1) == 1 and d1[0]["who"] == A and "*" not in
      d1[0]["text"])
line1 = f"*{d1[0]['text']}*" if d1 else "?"
check("N1b. the record carries it ONCE, asterisk-wrapped",
      len(entries_with(d1[0]["text"] if d1 else "?")) == 1
      and stage_lines() == [line1])
hist1 = list(main.session_history)
check("N1c. ...after her own speech: [lord, her words, her move]",
      len(hist1) == 3 and hist1[1][0] == nA["name"]
      and "Aye, my lord." in str(hist1[1][1])
      and str(hist1[2][1]) == line1)
check("N1d. ...filed under HER name, so history[-1][0] is still the last "
      "speaker (never 'Narrator')",
      hist1[-1][0] == nA["name"] and hist1[-1][0] != "Narrator")
check("N1e. ...and it renders bare, with no name in front of it",
      len(hist1) > 2
      and main._render_history_line(hist1[2][0], hist1[2][1]) == line1 + "\n")
check("N1f. the body truly moved (she is booked on the bench)",
      str((pose_book.get(conn, A, now()) or {}).get("station") or "")
      .startswith(BENCH))

# ===========================================================================
# N2. A restated sit: she already holds the place — nothing is said.
# ===========================================================================
main.session_history.clear()
main.session_history.append((PNAME, "Stay there."))
t2 = turn(structured(acts=[SIT]))
check("N2. a restated sit: no deed and no new stage line",
      not done(t2) and stage_lines() == [] and len(main.session_history) == 2)

# ===========================================================================
# N3. The approach: a deed now, naming the target, and a line once.
# ===========================================================================
reset()
t3 = turn(structured(acts=[APPROACH]))
d3 = done(t3)
check("N3. approach files NO deed for the box (it draws the step from "
      "`actions`; a deed too read twice)",
      len(d3) == 0 and t3.get("move_to") == "approach"
      and any(a.get("verb") == "approach" for a in (t3.get("actions") or [])))
check("N3b. ...and the record carries it once, after her words",
      stage_lines() == [f"*{nA['name']} steps closer to {PNAME}.*"]
      and str(main.session_history[-1][1]).startswith("*")
      and main.session_history[-1][0] == nA["name"])

# ===========================================================================
# N4. A seat and a step in one turn: the seat outranks the step.
# ===========================================================================
reset()
t4 = turn(structured(acts=[SIT, APPROACH]))
check("N4. sit + approach: one deed (the seat), one stage line (the seat's)",
      len(done(t4)) == 1 and "steps closer" not in done(t4)[0]["text"]
      and len(stage_lines()) == 1)

# ===========================================================================
# N5. A seat and a turn away: two deeds, two lines, in order, each once.
# ===========================================================================
reset()
t5 = turn(structured(acts=[SIT, FACE]))
d5 = done(t5)
check("N5. sit + face: two done deeds", len(d5) == 2)
check("N5b. ...two stage lines, in the order they happened, each once",
      stage_lines() == [f"*{d['text']}*" for d in d5]
      and all(len(entries_with(d["text"])) == 1 for d in d5))

# ===========================================================================
# N6. A let-go already rides her own line: said once, not twice.
# ===========================================================================
reset()
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
t6 = turn(structured(acts=[{"verb": "let_go"}]))
d6 = done(t6)
check("N6. her let-go is one done deed on the wire",
      len(d6) == 1 and d6[0]["who"] == A)
check("N6b. ...and its text is in the transcript exactly ONCE, inside her "
      "own line (no second, bare copy)",
      d6 and len(entries_with(d6[0]["text"])) == 1
      and stage_lines() == [])

# ===========================================================================
# N7. A background scene (no player) is left exactly as before.
# ===========================================================================
reset()
sess7 = parley_session.NpcParley([A, B])
t7 = parley_turn.resolve_turn(
    main, conn, _Fake(structured(acts=[SIT])), None, NPCS, NPC_DICT, NPCS,
    nA, {"bid": 10, "interrupt": False, "motive": "x"}, actor=None,
    source_text=None, trade_side_effects=False, full_brackets=False,
    sess=sess7, tag="probe")
check("N7. a background scene: the sit is a deed on the wire, but its "
      "history keeps ONLY her line (index-aligned bookkeeping untouched)",
      len(done(t7)) == 1 and len(sess7.history) == 1)

# ===========================================================================
# N8. The box-only deeds are not filed: a whitelist, not a filter.
# ===========================================================================
reset()
import inspect  # noqa: E402
_src = inspect.getsource(parley_turn.resolve_turn_steps)
check("N8. the attempt's and the bite's deeds stay out of the record: only "
      "the body-move sites call _file_body_deed",
      "turn_deeds.extend(_tried.get(\"deeds\") or [])" in _src
      and "_file_body_deed(_tried" not in _src
      and "_file_body_deed(_hs_bt" not in _src
      and _src.count("_file_body_deed(") >= 7)

# ===========================================================================
# P1. The player's chips: the beat reaches the record once, the box not twice.
# ===========================================================================
import act_engine  # noqa: E402


def chips(toks):
    out = {}
    res = main._execute_player_tokens(conn, player, NPCS, toks, now(),
                                      out=out)
    return res, out


reset()
(b1, _e1, act1, _r1, _p1, _v1, _l1), o1 = chips(
    [{"verb": "sit", "target_id": BENCH}])
hl1 = (act1 or {}).get("history_line")
check("P1. a sit chip: the act carries a history line", bool(hl1))
check("P1b. ...it is in the beats (-> session_history) exactly once",
      b1.count(hl1) == 1)
check("P1c. ...and the box gets no second line for it (the `act` payload "
      "is its one line there)",
      not o1["deeds"]
      and all(hl1.strip("*") != d.get("text") for d in o1["deeds"]))
(b2, _e2, act2, *_r2), o2 = chips([{"verb": "sit", "target_id": BENCH}])
check("P1d. a restated sit adds nothing to the beats",
      b2 == [] and not (act2 or {}).get("history_line"))
(b3, _e3, act3, *_r3), o3 = chips([{"verb": "stand"}])
hl3 = (act3 or {}).get("history_line")
check("P1e. a stand chip is in the beats once too",
      bool(hl3) and b3.count(hl3) == 1 and not o3["deeds"])
(b4, _e4, act4, *_r4), o4 = chips([{"verb": "kneel"}])
hl4 = (act4 or {}).get("history_line")
check("P1f. ...and a kneel", bool(hl4) and b4.count(hl4) == 1)
# The bind gate's line is not filed twice: he sits with his partner embraced.
reset()
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
(b5, _e5, act5, *_r5), o5 = chips([{"verb": "sit", "target_id": BENCH}])
hl5 = (act5 or {}).get("history_line")
check("P1g. sitting in an embrace: his own line, then the partner's "
      "(brought along) — no line filed twice",
      bool(hl5) and b5[0] == hl5 and len(b5) == len(set(b5)) and len(b5) >= 1)
check("P1h. ...and the box's lines are the bind gate's alone (his own sit "
      "is never a deed there)",
      all(d.get("text") != hl5.strip("*") for d in o5["deeds"]))

# ===========================================================================
# T. The tender hand's HOW (2026-10-06): a `touch` act's `do` names the hand
#    (touch / peck / stroke / caress). The record line is worded by the verb,
#    once; the wire's `actions` entry carries the verb; a romantic hand at a
#    soul romance is barred for falls back to a plain touch.
# ===========================================================================
from db import contact_engine as ce  # noqa: E402

check("T0. the stage: the lord is a grown soul romance is open to",
      not ce.romance_barred(conn, A, pid))


def touch_act(do, target=None):
    a = {"verb": "touch", "target": target or PLAYER_AL}
    if do is not None:
        a["do"] = do
    return a


def contact_actions(t):
    return [a for a in (t or {}).get("actions") or []
            if a.get("kind") == "contact"]


def said(text):
    """How many times `text` stands in the whole record."""
    return sum(str(t).count(text) for _s, t in main.session_history)


reset()
t_c = turn(structured(acts=[touch_act("caress")]))
_line_c = f"*{nA['name']} caresses {PNAME}.*"
check("T1. do=caress: the record reads the caress line ONCE",
      said(_line_c) == 1 and said("caresses") == 1)
check("T1b. ...the actions entry and the contact block carry verb caress",
      [a.get("verb") for a in contact_actions(t_c)] == ["caress"]
      and (t_c.get("contact") or {}).get("verb") == "caress")
check("T1c. ...no deed for the box beside the act line",
      not [d for d in done(t_c) if "caress" in (d.get("text") or "")])

# THE VERB FENCE (2026-11-10): a hand off the `touch` enum (stroke, pat, no
# `do`) is no deed the grammar offers, so under json_schema the server drops
# it as the fence always would have. The executor's reading of such a stray
# lives on the json_object FALLBACK, the lane T2 and the off-enum T4s ride.
reset()
t_s = turn(structured(acts=[touch_act("stroke")]), refuse_schema=True)
check("T2. do=stroke is FOLDED into caress (2026-10-07): "
      "'<Name> caresses <lord>.' once, verb caress, no 'strokes' line",
      said(f"*{nA['name']} caresses {PNAME}.*") == 1
      and said("strokes") == 0
      and [a.get("verb") for a in contact_actions(t_s)] == ["caress"])

reset()
t_p = turn(structured(acts=[touch_act("peck")]))
_line_p = f"*{nA['name']} kisses {PNAME} lightly on the cheek.*"
check("T3. do=peck: the record reads the cheek line ONCE",
      said(_line_p) == 1 and said("lightly on the cheek") == 1)
check("T3b. ...the actions entry carries verb peck (the box draws it)",
      [a.get("verb") for a in contact_actions(t_p)] == ["peck"]
      and (t_p.get("contact") or {}).get("verb") == "peck")

for _do in ("touch", None, "pat"):
    reset()
    t_t = turn(structured(acts=[touch_act(_do)]),
               refuse_schema=(_do != "touch"))
    check(f"T4. do={_do!r}: a plain touch (the old line, once)",
          said(f"*{nA['name']} touches {PNAME}.*") == 1
          and [a.get("verb") for a in contact_actions(t_t)] == ["touch"])

# A romantic hand at a soul romance is barred for: a plain touch, never
# stroked or caressed, nothing dropped. B is made a child for the test.
_b_dob = rows("MATCH (c:Character {id: $id}) RETURN c.dob", {"id": B})[0][0]
conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
             {"id": B, "d": _today.replace(year=_today.year - 10, day=1)})
try:
    check("T5a. B is barred for romance now",
          ce.romance_barred(conn, A, B))
    _mb = deed_menu.build_deed_menu(conn, nA, ALL, None,
                                    locations=main.character_locations)
    _tab = {}
    for _v in deed_menu.act_variants(_mb):
        _pr = _v.get("properties") or {}
        if (_pr.get("verb") or {}).get("const") == "touch":
            for _al in (_pr.get("target") or {}).get("enum") or []:
                _tab[(_mb.get("alias") or {}).get(_al, _al)] = \
                    list((_pr.get("do") or {}).get("enum") or [])
    check("T5b. the menu grammar: the barred child's touch has no caress "
          "(stroke is folded into it and no longer offered); the lord's "
          "keeps touch, peck, caress",
          _tab.get(B) == ["touch", "peck"]
          and _tab.get(pid) == ["touch", "peck", "caress"])
    B_AL = deed_menu.alias_for(_mb, B)
    for _do in ("caress", "stroke"):
        # (The verb fence: under json_schema a romantic hand at the barred
        # child is not on her enum and is DROPPED; the executor's own second
        # line - the fall back to a touch - is the json_object fallback's.)
        reset()
        t_b = turn(structured(acts=[touch_act(_do, B_AL)]),
                   refuse_schema=True)
        check(f"T5c. a {_do} at the barred child falls back to a touch: "
              f"'touches', once, verb touch",
              said(f"*{nA['name']} touches {nB['name']}.*") == 1
              and said("caresses") == 0 and said("strokes") == 0
              and [a.get("verb") for a in contact_actions(t_b)] == ["touch"])
    reset()
    t_bp = turn(structured(acts=[touch_act("peck", B_AL)]))
    check("T5d. a peck at the child stays a peck (friendly)",
          said(f"*{nA['name']} kisses {nB['name']} lightly on the cheek.*")
          == 1)
finally:
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                 {"id": B, "d": _b_dob})

for _cid in (A, B, pid):
    pose_book.release(conn, _cid)
ie.clear_held_poses()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
