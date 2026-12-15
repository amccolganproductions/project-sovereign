"""
Room-sees probe - the room sees HANDS, even under a whisper.

(User, 2026-10-06.) "People in the same room can see these actions even if the
people in the parley are whispering. It will be a great mechanic for getting
caught doing things later in crimes and punishment." Words stay private;
bodies do not. What this pins, through the real turn and the real chip lane:

  S1  a WHISPERED talk: an NPC's caress at the lord reaches the awake
      bystander's witnessed feed as the STAGE line (once), never her whispered
      words; a sleeper is told nothing; a soul outside the room is told
      nothing; the member has it once (no double)
  S2  the same act in a talk that is NOT whispered: the bystander has it ONCE
      (the whole turn already reached her through the talk's own feed - no
      second copy from the eyeshot door)
  S3  her body-move line (a seat taken) under a whisper reaches the bystander
      too, once; her words still do not
  M1  a lover pair (IS_LOVER, not openly bound): a caress seen writes a REAL
      memory with the verbatim text to at most TWO witnesses who identify both
      souls - not the sleeper, not the one who cannot name the lord, not the
      two souls, not the player's own eyes; importance 7; ABOUT both souls
  M2  a repeat inside the cooldown writes none (even for the third witness)
  M3  an openly bound pair (MARRIED_TO or CONCUBINE_OF, either direction)
      writes nothing; the stage line is still seen
  M4  every romantic kind has its verbatim text: stroke, caress, kiss, embrace,
      be_intimate, lie_together (and the legacy lie_with)
  M5  a kiss TAKEN (the lord's offer, her accept) is seen and remembered; a kiss
      REFUSED is seen (the line) and remembered by no one
  P1  the PLAYER's caress chip: seen likewise (stage line to the bystander,
      not the sleeper, not the member twice) and remembered likewise
  P2  the player's touch chip (a friendly hand): seen, never remembered

The LLM is a fake that returns canned structured turns. Runs on a COPY of the
world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe room_sees_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn     # noqa: E402
import scene_context   # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import deed_menu, eyeshot, pose_book  # noqa: E402
from db import door_locks, sneak_state        # noqa: E402
from db import drama_engine as de             # noqa: E402
from db import idle_engine as ie              # noqa: E402
from db import when as _when                  # noqa: E402
from db.ages import is_infant                 # noqa: E402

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
# The stage: the player's keep room; a speaker, three awake witnesses who know
# both faces, a sleeper who knows both, a soul who cannot name the lord, and
# a soul in another room.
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


def _pick_souls():
    found = [r for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "AND c.pregnant_due IS NULL "
        "RETURN c.id, c.name, c.dob ORDER BY c.id")
        if _grown(r[2])]
    # The speaker must be nobody's wife-or-concubine to the lord already, or
    # the lover-pair checks would be asked of a bound pair.
    return [s for s in found
            if not eyeshot.openly_bound(conn, s[0], pid)][:8]


souls = _pick_souls()
if len(souls) < 8:
    import datetime as _dt
    from db import placeholder_generator as _pg
    _rel_rows = rows(
        "MATCH (c:Character {id: $p})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
        "RETURN r.id ORDER BY r.id LIMIT 1", {"p": pid})
    _rel_id = _rel_rows[0][0] if _rel_rows else None
    _mint_dob = _today - _dt.timedelta(days=25 * 365)
    for _idx in range(8 - len(souls)):
        _mcid = f"ch_room_sees_probe_{_idx}"
        _mgender = "Female" if _idx % 2 == 0 else "Male"
        _pool = _pg.FEMALE_NAMES if _mgender == "Female" else _pg.MALE_NAMES
        _mname = f"{_pool[_idx % len(_pool)]} of Northwatch"
        _pg.insert_placeholder_char(
            conn, _mcid, _mname, _mint_dob, _mgender,
            is_noble=True, roles=["Resident", "Courtier"],
            visible_traits=["Honest"], religion_id=_rel_id)
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
            {"id": _mcid})
        if _rel_id:
            conn.execute(
                "MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                "CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                {"c": _mcid, "r": _rel_id})
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"c": _mcid, "l": ROOM})
    souls = _pick_souls()
check("0b. a cast of eight grown, unbound souls stands ready",
      len(souls) == 8)
A, W1, W2, W3, S, U, FAR, X = (s[0] for s in souls)
NAME = {s[0]: s[1] for s in souls}
for _cid in (A, W1, W2, W3, S, U, X):
    move_engine._write_both(_cid, ROOM)
_far_room = rows("MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.id <> $r "
                 "RETURN r.id ORDER BY r.id", {"r": ROOM})[0][0]
move_engine._write_both(FAR, _far_room)
# The stage is EMPTY but for the cast. A sparser, crowded world (northwatchmoor:
# 23 souls in the keep room) fills who_sees's 12-soul limit (sorted by cid) and
# cuts the cast off - a HARNESS assumption, not a defect of the eyeshot lane.
for _cid, _rm in list(main.character_locations.items()):
    if _rm == ROOM and _cid not in (A, W1, W2, W3, S, U, X, pid):
        move_engine._write_both(_cid, _far_room)
for _cid in (A, W1, W2, W3, S, U, FAR, X, pid):
    pose_book.release(conn, _cid)

# Who can name whom (witness_identifies: KNOWS_NAME and HAS_MET, both).
for _obs in (W1, W2, W3, S, X):
    for _subj in (A, pid):
        for _rel in ("HAS_MET", "KNOWS_NAME"):
            conn.execute(
                f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                f"CREATE (a)-[:{_rel}]->(b)", {"a": _obs, "b": _subj})
# Clear any pre-existing acquaintance between U and the lord (an unplayed
# world may have picked a household/council member for U).
for _rel in ("HAS_MET", "KNOWS_NAME"):
    for _src, _dst in ((U, pid), (pid, U)):
        conn.execute(
            f"MATCH (:Character {{id: $a}})-[r:{_rel}]->(:Character {{id: $b}}) "
            f"DELETE r", {"a": _src, "b": _dst})
for _rel in ("HAS_MET", "KNOWS_NAME"):          # U knows A, not the lord
    conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                 f"CREATE (a)-[:{_rel}]->(b)", {"a": U, "b": A})
for _rel in ("HAS_MET", "KNOWS_NAME"):          # FAR knows both, far away
    for _subj in (A, pid):
        conn.execute(
            f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
            f"CREATE (a)-[:{_rel}]->(b)", {"a": FAR, "b": _subj})

# The clock decides who sleeps; this probe decides it instead.
SLEEPERS = {S}
_orig_obs = sneak_state._observer_state


def _obs(member, hour, day_key):
    st = dict(_orig_obs(member, hour, day_key) or {})
    st["asleep"] = member.get("cid") in SLEEPERS
    st["on_watch"] = False
    return st


sneak_state._observer_state = _obs

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid):
    return by_id.get(cid) or {"id": cid, "name": NAME.get(cid, "someone"),
                              "roles": [], "role_desc": "someone"}


nA = _npc(A)
NPCS = [_npc(c) for c in (A, W1, W2, W3, S, U, X)]
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS
PNAME = player["name"]
ANAME = nA["name"]
ROOM_NAME = (door_locks._room_row(conn, ROOM) or {}).get("name") or ""
ROOMP = scene_context.room_phrase(ROOM_NAME) or "the chamber"
WITNESSES = (W1, W2, W3)


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Fake:
    def __init__(self, reply):
        self.calls = []
        self.reply = reply
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = outer.reply
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=(), speech="Aye, my lord.", voice="normal", reply=None):
    t = {"thought": "t"}
    if reply is not None:
        t["reply_to_offer"] = reply
    t.update({"acts": list(acts), "speech": speech, "beat": "",
              "feelings": [], "mood": None, "voice": voice,
              "leave_room": False, "order": None, "resolve": None,
              "order_response": None, "note_to_self": None,
              "stated_facts": {}, "change_clothing": None})
    return t


def drop_edges(rel, a, b):
    """Directed deletes only (the undirected form is refused)."""
    for x, y in ((a, b), (b, a)):
        try:
            conn.execute(f"MATCH (p:Character {{id: $x}})-[r:{rel}]->"
                         f"(q:Character {{id: $y}}) DELETE r",
                         {"x": x, "y": y})
        except Exception:
            pass


def reset():
    ie.clear_held_poses()
    for _c in (A, W1, W2, W3, S, U, X):
        ie._notes.pop(_c, None)
    for _c in (A, W1, W2, W3, S, U, X, pid):
        pose_book.release(conn, _c)
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, A}
    main.turns_since_last_speech = {A: 0}
    main.pending_join_requests = set()
    main.session_history = _when.Transcript()
    main.session_history.append((PNAME, "Come here."))
    main.witnessed_history = _when.WitnessBook()
    main.is_whispering = False
    main.romance_sight_cooldown = {}
    main.bed_rolled_with.clear()
    main.intimacy_begun_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None
    main.parley_stances.clear()
    main.parley_poses.clear()
    snapshot_mems()


def turn(reply, winner=nA, reach=None):
    return parley_turn.resolve_turn(
        main, conn, _Fake(reply), player, NPCS, NPC_DICT, ALL, winner,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Well?", trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe", reach=reach)


_m = deed_menu.build_deed_menu(conn, nA, ALL, None,
                               locations=main.character_locations)
PLAYER_AL = deed_menu.alias_for(_m, pid)
BENCH = "loc_roomsees_bench"
probe_fixtures.create_cypher(conn,
    "CREATE (a:LocationNode {id: $id, name: 'Probe Bench', type: "
    "'AssetPoint', x: 0.0, y: 0.0, elevation: 0.0, local_x: 1.0, "
    "local_y: 0.0, width: 0.0, height: 0.0, z_level: 0, polygon: '[]', "
    "blob: $b})", {"id": BENCH, "b": json.dumps({"yaw": 0.0})})
conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
             "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": BENCH})
_m2 = deed_menu.build_deed_menu(conn, nA, ALL, None,
                                locations=main.character_locations)
BENCH_AL = deed_menu.alias_for(_m2, f"{BENCH}:a")
check("0c. the lord and the bench have menu aliases",
      bool(PLAYER_AL) and BENCH_AL != f"{BENCH}:a")

CARESS = {"verb": "touch", "target": PLAYER_AL, "do": "caress"}
WHISPER_WORDS = "Closer, my lord, and softly, that none may hear."


def fed(cid, text):
    """How many times `text` stands in this soul's witnessed feed."""
    return sum(str(t).count(text)
               for _s, t in main.witnessed_history.get(cid, []))


def spoken_in(cid, text):
    return fed(cid, text) > 0


CAST = (A, W1, W2, W3, S, U, X, FAR, pid)
BASE_MEMS = {}


def snapshot_mems():
    """The world already holds memories of its own ("Saw ..." among them),
    and every earlier step of this probe wrote some: `mems` counts only what
    was written since the last snapshot (reset() takes one)."""
    for c in CAST:
        BASE_MEMS[c] = {r[0] for r in rows(
            "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
            "RETURN m.id", {"c": c})}


snapshot_mems()


def mems(cid, like="Saw "):
    return [(s_, i_) for mid, s_, i_ in rows(
        "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
        "WHERE m.subjective_summary STARTS WITH $p "
        "RETURN m.id, m.subjective_summary, m.importance ORDER BY m.id",
        {"c": cid, "p": like}) if mid not in BASE_MEMS.get(cid, ())]


def lovers(on=True):
    drop_edges("IS_LOVER", A, pid)
    if on:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_LOVER]->(b), (b)-[:IS_LOVER]->(a)",
                     {"a": A, "b": pid})


def seen_caress(actor_name, other_name, verb="caress"):
    return (f"Saw {actor_name} {verb} {other_name} in {ROOMP}, "
            f"as a lover would.")


# ===========================================================================
# S1. A WHISPERED talk: the stage line is seen, the words are not.
# ===========================================================================
reset()
lovers(False)
main.is_whispering = True
t1 = turn(structured(acts=[CARESS], speech=WHISPER_WORDS, voice="whisper"))
LINE = f"*{ANAME} caresses {PNAME}.*"
check("S1a. the talk is whispered (the turn's voice stuck)",
      main.is_whispering is True)
check("S1b. the awake bystanders are told the stage line, ONCE each",
      all(fed(w, LINE) == 1 for w in (W1, W2, W3, X, U)))
check("S1c. ...and not one of her whispered WORDS reached any of them",
      not any(spoken_in(w, "Closer, my lord") for w in (W1, W2, W3, X, U)))
check("S1d. a sleeper is told nothing", not main.witnessed_history.get(S))
check("S1e. a soul in another room is told nothing",
      not main.witnessed_history.get(FAR))
check("S1f. the member (the speaker herself) has the turn ONCE, words and "
      "line together - no second copy from the room's door",
      fed(A, LINE) == 1 and spoken_in(A, "Closer, my lord"))
check("S1g. the lord (the player) is never put in the bystanders' feed",
      not main.witnessed_history.get(pid))

# ===========================================================================
# S2. The same act, NOT whispered: nobody is told twice.
# ===========================================================================
reset()
t2 = turn(structured(acts=[CARESS], speech="Closer, my lord.", voice="normal"))
check("S2a. not whispered: each awake bystander has the line ONCE (it came "
      "with the whole turn)",
      all(fed(w, LINE) == 1 for w in (W1, W2, W3, X, U)))
check("S2b. ...and the speech reached them too (it was no whisper)",
      all(spoken_in(w, "Closer, my lord") for w in (W1, W2, W3, X, U)))
check("S2c. a sleeper in `npcs` keeps the old behaviour (the whole turn "
      "reached every present soul): no second copy either",
      fed(S, LINE) <= 1)

# ===========================================================================
# S3. Her BODY's move under a whisper: seen once, her words still not.
# ===========================================================================
reset()
main.is_whispering = True
t3 = turn(structured(acts=[{"verb": "sit", "target": BENCH_AL}],
                     speech="Hush, my lord, hush.", voice="whisper"))
_sit = [d["text"] for d in (t3.get("deeds") or [])
        if d.get("style") == "done"]
check("S3a. her sit rode the box as one done deed", len(_sit) == 1)
check("S3b. the awake bystander has the sit line ONCE (stage line, "
      "asterisk-wrapped), no whispered word",
      _sit and all(fed(w, f"*{_sit[0]}*") == 1 for w in (W1, W2, W3))
      and not any(spoken_in(w, "Hush, my lord") for w in (W1, W2, W3)))
check("S3c. ...a sleeper has nothing", not main.witnessed_history.get(S))

# ===========================================================================
# M1. A lover pair, not openly bound: a REAL memory, verbatim, at most two.
# ===========================================================================
reset()
lovers(True)
check("M0. the pair is not openly bound (IS_LOVER is the secret kind)",
      not eyeshot.openly_bound(conn, A, pid))
main.is_whispering = True
before = rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]
turn(structured(acts=[CARESS], speech=WHISPER_WORDS, voice="whisper"))
TEXT_AP = seen_caress(ANAME, PNAME)
held = {c: [t for t, _i in mems(c)] for c in (W1, W2, W3)}
holders = [c for c, ts in held.items() if TEXT_AP in ts]
check("M1a. a witness memory with the VERBATIM text was written, to at "
      "most TWO of the three who know both faces",
      len(holders) == 2 and holders == sorted(holders)
      and sum(len(ts) for ts in held.values()) == 2)
check("M1b. ...importance 7, and it is about both souls",
      all(i == 7 for c in holders for _t, i in mems(c))
      and all(
          {r[0] for r in rows(
              "MATCH (m:MemoryNode)-[:ABOUT_CHARACTER]->(c:Character) "
              "WHERE m.id STARTS WITH 'mem_ev_sight_caress_' "
              "AND c.id = $c RETURN m.id", {"c": c})}
          >= {r[0] for h in holders for r in rows(
              "MATCH (:Character {id: $h})-[:HAS_MEMORY]->(m:MemoryNode) "
              "WHERE m.subjective_summary = $t RETURN m.id",
              {"h": h, "t": TEXT_AP}) if r[0] not in BASE_MEMS[h]}
          for c in (A, pid)))
check("M1c. ...never the sleeper, the soul who cannot name the lord, the "
      "far soul, the two souls themselves or the lord's own eyes",
      not any(mems(c) for c in (S, U, FAR, A, pid)))
check("M1d. nothing else was written (two memories in the whole world)",
      rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0] == before + 2)

# M2. A repeat inside the cooldown writes none for the two who already had the sight. The cooldown is stamped
# only on witnesses who RECEIVED the memory (jealousy review, 11-02), so the third, crowded out of the cap the
# first time, now gets it.
turn(structured(acts=[CARESS], speech=WHISPER_WORDS, voice="whisper"))
_held2 = {c: [t for t, _i in mems(c)] for c in (W1, W2, W3)}
check("M2. a repeat in the cooldown writes none for the two who had it; the third, who had none, now has it",
      all(len([t for t in _held2[c] if t == TEXT_AP]) == 1 for c in holders)
      and sum(len([t for t in ts if t == TEXT_AP]) for ts in _held2.values()) == 3
      and not any(mems(c) for c in (S, U, FAR, A, pid)))
_n_far = eyeshot.remember_romantic_sight(
    conn, main, ROOM, A, pid, "caress", main.character_locations,
    now() + eyeshot.ROMANCE_SIGHT_COOLDOWN_MIN + 1)
check("M2b. ...and past the cooldown the sight is remembered afresh "
      "(a new moment, a new memory id)",
      _n_far == 2)

# ===========================================================================
# M3. An openly bound pair writes nothing - the line is still seen.
# ===========================================================================
for label, rel, src, dst in (
        ("MARRIED_TO, lord->her", "MARRIED_TO", pid, A),
        ("MARRIED_TO, her->lord", "MARRIED_TO", A, pid),
        ("CONCUBINE_OF, she is his", "CONCUBINE_OF", A, pid),
        ("CONCUBINE_OF, reversed", "CONCUBINE_OF", pid, A)):
    reset()
    lovers(True)
    conn.execute(
        f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
        f"CREATE (a)-[:{rel}]->(b)", {"a": src, "b": dst})
    main.is_whispering = True
    b4 = rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]
    turn(structured(acts=[CARESS], speech=WHISPER_WORDS, voice="whisper"))
    check(f"M3. {label}: openly bound, so the caress writes NO memory",
          eyeshot.openly_bound(conn, A, pid)
          and rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0] == b4)
    check(f"M3b. {label}: ...but the room still SEES the hand",
          all(fed(w, LINE) == 1 for w in (W1, W2, W3)))
    drop_edges(rel, A, pid)
lovers(False)

# ===========================================================================
# M4. Every romantic kind has its verbatim text.
# ===========================================================================
lovers(True)
_texts = {
    "stroke": f"Saw {ANAME} stroke {PNAME} in {ROOMP}, as a lover would.",
    "caress": f"Saw {ANAME} caress {PNAME} in {ROOMP}, as a lover would.",
    "kiss": f"Saw {ANAME} and {PNAME} kiss in {ROOMP}.",
    "embrace": f"Saw {ANAME} and {PNAME} in a lover's embrace in {ROOMP}.",
    "be_intimate": f"Saw {ANAME} and {PNAME} lying together in {ROOMP}.",
    "lie_together": f"Saw {ANAME} and {PNAME} lying together in {ROOMP}.",
    "lie_with": f"Saw {ANAME} and {PNAME} lying together in {ROOMP}.",
}
_t = now() + 5000
for kind, text in _texts.items():
    reset()
    _t += 1000
    n = eyeshot.remember_romantic_sight(
        conn, main, ROOM, A, pid, kind, main.character_locations, _t)
    got = [t for c in WITNESSES for t, _i in mems(c) if t == text]
    check(f"M4. {kind}: the verbatim memory, to two witnesses",
          n == 2 and len(got) >= 2)
check("M4b. a friendly or unknown kind writes nothing (touch, peck, hug)",
      all(eyeshot.remember_romantic_sight(
          conn, main, ROOM, A, pid, k, main.character_locations, _t + 9000)
          == 0 for k in ("touch", "peck", "hug", "dance")))
check("M4c. a masked-stranger witness cannot testify: U (who cannot name the "
      "lord) alone in the room writes nothing",
      eyeshot.remember_romantic_sight(
          conn, type("M_", (), {"romance_sight_cooldown": {}})(), ROOM, A,
          pid, "caress", {A: ROOM, pid: ROOM, U: ROOM}, _t + 20000) == 0)

# ===========================================================================
# M5. A kiss TAKEN is seen and remembered; a kiss REFUSED is seen only.
# ===========================================================================


def player_reach(verb):
    return {"verb": verb, "target_cid": A, "target_name": ANAME,
            "actor_cid": pid, "actor_name": PNAME}


reset()
lovers(True)
main.is_whispering = True
b5 = rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]
t5 = turn(structured(reply="accept", speech=WHISPER_WORDS, voice="whisper"),
          reach=player_reach("kiss"))
KISS = f"Saw {PNAME} and {ANAME} kiss in {ROOMP}."
check("M5a. a kiss the lord offered and she TOOK: the verbatim kiss memory, "
      "to two witnesses",
      sum(1 for c in WITNESSES for t, _i in mems(c) if t == KISS) == 2
      # the verbatim kiss memory is written exactly twice. Since bf1107 U4 a
      # bystander's own pda_reaction ("... kissing ...; looked away") is a
      # further, different memory: so count the verbatim kind, not every row
      and rows("MATCH (m:MemoryNode) WHERE m.subjective_summary = $k "
               "RETURN count(m)", {"k": KISS})[0][0] == 2)
_kiss_line = next((d["text"] for d in (t5.get("deeds") or [])
                   if d.get("style") == "done"), None)
check("M5b. ...and the settled line reached the bystanders (stage line, once, "
      "no whispered words)",
      _kiss_line and all(fed(w, _kiss_line) >= 1 for w in (W1, W2, W3))
      and not any(spoken_in(w, "Closer, my lord") for w in (W1, W2, W3))
      and not main.witnessed_history.get(S))
reset()
lovers(True)
b6 = rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]
t6 = turn(structured(reply="decline", speech="Not here.", voice="normal"),
          reach=player_reach("kiss"))
_decl = next((d["text"] for d in (t6.get("deeds") or [])
              if d.get("style") == "declined"), None)
check("M5c. a kiss REFUSED writes no memory (nothing romantic happened)",
      rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0] == b6)
check("M5d. ...the refusal line is in the room's feed",
      _decl and all(fed(w, _decl) >= 1 for w in (W1, W2, W3)))

# ===========================================================================
# P1. The PLAYER's caress chip: seen likewise, remembered likewise.
# ===========================================================================
reset()
lovers(True)
out = {}
b7 = rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]
res = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "caress", "target_cid": A}], now(),
    out=out)
CH_LINE = f"*{PNAME} caresses {ANAME}.*"
check("P1a. the caress chip lands (a done verdict and its beat)",
      any(v.get("verb") == "caress" and v.get("outcome") == "done"
          for v in res[5]) and CH_LINE in res[0])
check("P1b. the awake bystanders are told the beat ONCE; the sleeper, the "
      "far soul and the member (who has it in the record) are not told "
      "through the room's door",
      all(fed(w, CH_LINE) == 1 for w in (W1, W2, W3, X, U))
      and not main.witnessed_history.get(S)
      and not main.witnessed_history.get(FAR)
      and fed(A, CH_LINE) == 0)
CH_TEXT = f"Saw {PNAME} caress {ANAME} in {ROOMP}, as a lover would."
check("P1c. ...and the lover pair's caress is remembered: the verbatim text, "
      "two of the three who know both faces",
      sum(1 for c in WITNESSES for t, _i in mems(c) if t == CH_TEXT) == 2
      and rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0] == b7 + 2
      and not any(mems(c) for c in (S, U, FAR, A, pid)))
reset()
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "CREATE (a)-[:MARRIED_TO]->(b)", {"a": pid, "b": A})
b8 = rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]
main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "caress", "target_cid": A}], now(), out={})
check("P1d. the lord caressing his own wife: seen, remembered by no one",
      fed(W1, CH_LINE) == 1
      and rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0] == b8)
drop_edges("MARRIED_TO", A, pid)

# ===========================================================================
# P2. The player's touch chip (a friendly hand): seen, never remembered.
# ===========================================================================
reset()
lovers(True)
b9 = rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0]
main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "touch", "target_cid": A}], now(), out={})
TOUCH_LINE = f"*{PNAME} touches {ANAME}.*"
check("P2. a friendly touch: the room sees it, nobody remembers it",
      all(fed(w, TOUCH_LINE) == 1 for w in (W1, W2, W3))
      and rows("MATCH (m:MemoryNode) RETURN count(m)")[0][0] == b9)

# ---------------------------------------------------------------------------
sneak_state._observer_state = _orig_obs
lovers(False)
for _cid in (A, W1, W2, W3, S, U, FAR, X, pid):
    pose_book.release(conn, _cid)
ie.clear_held_poses()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
