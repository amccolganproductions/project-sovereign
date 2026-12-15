"""
FACT SOURCE - a fact is read from where it TRULY lives (2026-10-06).

`db/soul.load_soul(x)` wants the `soul` COLUMN's JSON (a string, or a dict that
carries it). Two readers handed it a bare cid, read {} for everyone, and then
asked the sheet for things it never carried (faith, trade, roles, date of
birth - Character columns and a FOLLOWS_RELIGION edge):

  - name_knowledge.scan_text_for_facts: no listener ever learned a speaker's
    trade, faith or age from hearing them say it. (It ALSO called
    familiarity.record_learned_fact, which does not exist, inside a bare
    `except: return 0` - so even a sheet that had answered could not have
    written a thing. The write is familiarity.ensure_fact.)
  - main.generate_single_character_memory: the memory prompt's public faith
    was "rel_catholic" for everyone, the secret faith never appeared, and the
    traits / values / goals / secret / wound / faces all read "none".

Pins:
  A  the stated-fact scan, on the real graph: her trade / faith / age said
     aloud teach the listener (a KNOWS_FACT row, via 'said'); a FALSE trade /
     faith / age teaches nothing; the mechanics' roles (Shadow, Contact...)
     name no trade; the write is idempotent; the speaker never teaches
     herself; a speaker outside the cast teaches nothing
  B  the memory prompt, captured through a fake client: a non-Catholic soul's
     public faith is HER faith, a secret faith appears in the secret line, and
     the soul sheet / Character columns it was always meant to carry arrive
  C  THE DARK, THREE-PERSON PARLEY, through the REAL turn (resolve_turn): the
     lord and two strangers in an unlit room; the stranger's spoken line holds
     a given name and an age. On every NPC-line path (the chat winner, an
     interjection / cut-in, a first word) the lord learns the NAME and the
     AGE, the shape stops being a shape, the other stranger stays one, and
     the LORD's own words never teach an NPC's facts. A name only inside a
     *stage direction*, or a name that is not hers, teaches nothing.

Offline, deterministic: the LLM is a fake that returns canned structured JSON.
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe fact_source_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402  - boots the world copy as uvicorn would
import move_engine     # noqa: E402
import parley_turn     # noqa: E402
import world_clock     # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import familiarity as fam          # noqa: E402
from db import light_state as ls           # noqa: E402
from db import name_knowledge as nk        # noqa: E402
from db import noble_travel                # noqa: E402
from db import probe_harness               # noqa: E402
from db import religion_catalog as rc      # noqa: E402
from db import soul as soul_mod            # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


probe_harness.assert_single_identity()
conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id")[0]
NOW = de.now_abs(conn)
LABEL = main.DARK_FIGURE_LABEL


def wipe_facts(viewer, subject):
    """Forget what `viewer` learned of `subject` (directed deletes only)."""
    conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
                 "(b:Character {id: $b}) DELETE r",
                 {"a": viewer, "b": subject})


def wipe_name(viewer, subject):
    conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->"
                 "(b:Character {id: $b}) DELETE r",
                 {"a": viewer, "b": subject})


def age_on(dob, today):
    return today.year - dob.year - ((today.month, today.day)
                                    < (dob.month, dob.day))


def given_of(full):
    toks = full.split()
    i = 0
    while i < len(toks) and toks[i].rstrip(".").lower() in nk._HONORIFICS:
        i += 1
    return toks[i] if i < len(toks) else full


TODAY = de.date_of_abs(NOW)

# ===========================================================================
# A. The stated-fact scan, on the real graph
# ===========================================================================
print("\n--- A. what she says of herself ---")
CAND = rows(
    "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
    "WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.dob IS NOT NULL "
    "RETURN c.id, c.name, c.roles, c.dob, r.name, r.id ORDER BY c.id")
_NOT_TRADES = ({"character", "resident", "household", "npc"}
               | {g.lower() for g in nk._GENERIC_ROLES})


def trade_term(roles):
    return next((r for r in (roles or [])
                 if len(r) > 3 and r.lower() not in _NOT_TRADES), None)


S = None
for cid, nm, roles, dob, fname, fid in CAND:
    age = age_on(dob, TODAY)
    if 16 <= age <= 80 and trade_term(roles) and nk._name_pattern(nm):
        S = (cid, nm, trade_term(roles), age, fname, fid)
        break
check("A0 a soul with a real trade, a faith and an age to speak for", bool(S))
S_ID, S_NAME, S_TRADE, S_AGE, S_FAITH, S_FID = S
print(f"  speaker: {S_NAME} - {S_TRADE}, {S_AGE}, {S_FAITH}")
# Something she is NOT: a trade nobody in her roles holds, a faith that is not
# hers.
S_ROLES = {r.lower() for r in
           rows("MATCH (c:Character {id: $i}) RETURN c.roles", {"i": S_ID})[0][0]}
OTHER_TRADE = next(t for t in ("goldsmith", "falconer", "cooper", "thatcher",
                               "tanner") if t not in S_ROLES)
OTHER_FAITH = next(v["name"] for v in rc.CATALOG.values()
                   if v["name"] != S_FAITH)
CAST = [(S_ID, S_NAME)]


def say(text, listeners=(pid,), speaker=S_ID, cast=None):
    wipe_facts(pid, S_ID)
    n = nk.scan_text_for_facts(conn, text, speaker,
                               CAST if cast is None else cast,
                               list(listeners), NOW)
    return n, fam.learned_facts(conn, pid, S_ID)


n, got = say(f"I am the {S_TRADE.lower()}, and have been these many years.")
check("A1 her trade, said aloud, teaches the listener",
      "trade" in got and n >= 1, f"n={n} got={sorted(got)}")
check("A1 ...and only the trade", "age" not in got and "faith" not in got,
      f"got={sorted(got)}")
via = rows("MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
           "WHERE r.key = 'trade' RETURN r.via", {"a": pid, "b": S_ID})
check("A1 the row is a learned fact (via 'said'), not a claim",
      bool(via) and via[0][0] == "said", f"via={via}")
n, got = say(f"I am a {OTHER_TRADE}, as my father was.")
check("A2 a trade she does not hold teaches nothing",
      "trade" not in got and n == 0, f"n={n} got={sorted(got)}")

n, got = say(f"I follow {S_FAITH}, as my mother did.")
check("A3 her faith, named aloud, teaches the listener",
      "faith" in got and n >= 1, f"n={n} got={sorted(got)}")
n, got = say(f"I follow {OTHER_FAITH}, as my mother did.")
check("A4 a faith that is not hers teaches nothing",
      "faith" not in got and n == 0, f"n={n} got={sorted(got)}")

n, got = say(f"I have seen {S_AGE} winters.")
check("A5 her age, said aloud, teaches the listener",
      "age" in got and n >= 1, f"n={n} got={sorted(got)}")
n, got = say(f"I have seen {S_AGE + 7} winters.")
check("A6 an age that is not hers teaches nothing",
      "age" not in got and n == 0, f"n={n} got={sorted(got)}")

# Idempotent: the first telling taught; the second adds no row.
say(f"I have seen {S_AGE} winters.")
before = rows("MATCH (:Character {id: $a})-[r:KNOWS_FACT]->(:Character {id: $b}) "
              "RETURN count(r)", {"a": pid, "b": S_ID})[0][0]
n2 = nk.scan_text_for_facts(conn, f"Aye, {S_AGE} winters.", S_ID, CAST,
                            [pid], NOW)
after = rows("MATCH (:Character {id: $a})-[r:KNOWS_FACT]->(:Character {id: $b}) "
             "RETURN count(r)", {"a": pid, "b": S_ID})[0][0]
check("A7 saying it twice teaches it once", n2 == 0 and before == after,
      f"n2={n2} rows {before}->{after}")

# The speaker never teaches herself; a speaker outside the cast teaches nothing.
wipe_facts(S_ID, S_ID)
nk.scan_text_for_facts(conn, f"I have seen {S_AGE} winters.", S_ID, CAST,
                       [S_ID], NOW)
check("A8 the speaker is not her own listener",
      not rows("MATCH (:Character {id: $a})-[r:KNOWS_FACT]->"
               "(:Character {id: $a}) RETURN r", {"a": S_ID}))
# The lord may already know her NAME (a newer world seeds acquaintance);
# learned_facts reports that as the virtual key "name" and it is not a thing
# this scan teaches, so forget it: A9 asks what the scan taught, nothing else.
wipe_name(pid, S_ID)
n, got = say(f"I have seen {S_AGE} winters.", cast=[(pid, pname)])
check("A9 a speaker outside the cast teaches nothing", n == 0 and not got,
      f"n={n} got={sorted(got)}")

# The mechanics' brackets are not trades: "shadow" is an ordinary word.
sh = rows("MATCH (c:Character) WHERE 'Shadow' IN c.roles AND "
          "coalesce(c.is_dead, false) = false RETURN c.id, c.name "
          "ORDER BY c.id")
if sh:
    SH_ID, SH_NAME = sh[0]
    wipe_facts(pid, SH_ID)
    nk.scan_text_for_facts(
        conn, "We stood in the shadow of the keep, and contact was brief.",
        SH_ID, [(SH_ID, SH_NAME)], [pid], NOW)
    check("A10 a Shadow / Contact soul saying the word names no trade",
          "trade" not in fam.learned_facts(conn, pid, SH_ID))
else:
    check("A10 (vacuous: this world has no Shadow soul)", True)

# The graph is read in ONE match (plus the clock fallback, unused here).
roles, age, faith = nk._speaker_true_facts(conn, S_ID, NOW)
check("A11 the true facts come from the node and the faith edge",
      age == S_AGE and faith == S_FAITH and S_TRADE in roles,
      f"roles={roles} age={age} faith={faith!r}")
roles0, age0, faith0 = nk._speaker_true_facts(conn, "no-such-soul", NOW)
check("A11 an unknown soul has no facts to teach",
      roles0 == [] and age0 is None and faith0 == "")
_r, age_nc, _f = nk._speaker_true_facts(conn, S_ID, 0)
check("A11 with no usable clock the GameState date answers", age_nc == S_AGE,
      f"age={age_nc}")

# ===========================================================================
# B. The memory prompt
# ===========================================================================
print("\n--- B. the memory prompt ---")


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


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


MCAND = [c for c in CAND if c[5] != "rel_catholic"
         and c[0] != S_ID and nk._name_pattern(c[1])]
check("B0 a non-Catholic soul to remember", bool(MCAND))
M_ID, M_NAME, M_ROLES, _dob, M_FAITH, M_FID = MCAND[0]
WOUND = "a mule kicked her in the yard at harvest"
NEVER = "strike a child in anger"
FACE_PUB = "keeps her chin high before the household"
SHEET = {"wound": WOUND, "never_would": NEVER, "public_face": FACE_PUB,
         "private_face": "sits by the dark window and counts her debts",
         "likes": ["warm bread"], "dislikes": ["eels"]}
conn.execute("MATCH (c:Character {id: $i}) SET c.soul = $s",
             {"i": M_ID, "s": json.dumps(SHEET)})
SEC_FID = next(k for k, v in rc.CATALOG.items()
               if k != M_FID and k != "rel_catholic")
SEC_NAME = rc.CATALOG[SEC_FID]["name"]
conn.execute("MATCH (c:Character {id: $i})-[r:SECRETLY_FOLLOWS]->"
             "(x:ReligionNode) DELETE r", {"i": M_ID})
conn.execute("MATCH (c:Character {id: $i}), (x:ReligionNode {id: $x}) "
             "CREATE (c)-[:SECRETLY_FOLLOWS]->(x)", {"i": M_ID, "x": SEC_FID})
GOALS = rows("MATCH (c:Character {id: $i}) RETURN c.goals, c.values, "
             "c.visible_traits", {"i": M_ID})[0]

ps = soul_mod.prompt_sheet(conn, M_ID)
check("B1 prompt_sheet: the real sheet's own keys survive",
      ps.get("wound") == WOUND and ps.get("never_would") == NEVER
      and ps.get("likes") == ["warm bread"])
check("B1 prompt_sheet: faith and secret faith are religion IDS from the edges",
      ps.get("faith") == M_FID and ps.get("secret_faith") == SEC_FID,
      f"faith={ps.get('faith')!r} secret={ps.get('secret_faith')!r}")
check("B1 prompt_sheet: the columns the sheet never carried",
      ps.get("goals") == list(GOALS[0] or [])
      and ps.get("values") == list(GOALS[1] or [])
      and ps.get("visible_traits") == list(GOALS[2] or []))
check("B1 prompt_sheet: an unknown soul is an empty sheet",
      soul_mod.prompt_sheet(conn, "no-such-soul") == {})

_fake = _Fake({"summary": "I remember the evening well.", "importance": 5,
               "emotional_resonance": 5})
_real_client = main.ai_client
main.ai_client = _fake
try:
    main.generate_single_character_memory(
        M_ID, M_NAME, "a plain soul",
        [(M_NAME, "Good evening, my lord."), (pname, "And to you.")],
        [pid, M_ID], stm_written=True)
finally:
    main.ai_client = _real_client
check("B2 the memory prompt went to the model", len(_fake.calls) == 1,
      f"calls={len(_fake.calls)}")
SYS = (_fake.calls[0]["messages"][0]["content"] if _fake.calls else "")
M_PUB = rc.get(M_FID)["name"]
check("B2 the PUBLIC faith is hers, not the Catholic default",
      f"PUBLIC FAITH & RELIGION: {M_PUB}" in SYS
      and "PUBLIC FAITH & RELIGION: Catholicism" not in SYS,
      SYS.split("PUBLIC FAITH & RELIGION:")[-1][:60])
check("B2 the SECRET faith appears in the secret line",
      f"(secretly follows: {SEC_NAME}" in SYS,
      next((ln for ln in SYS.splitlines() if "Secret & Vulnerabilities" in ln),
           "")[:200])
check("B2 the soul sheet's own fields arrive (wound, never-would, faces)",
      WOUND in SYS and NEVER in SYS and FACE_PUB in SYS)
if GOALS[0]:
    check("B2 her goals arrive", str(list(GOALS[0])[0]) in SYS)
if GOALS[1]:
    check("B2 her values arrive", str(list(GOALS[1])[0]) in SYS)
trade_M = next((r for r in (M_ROLES or [])
                if r not in ("Resident", "Household", "Player", "Liege",
                             "Shadow", "Contact")), None)
if trade_M:
    check("B2 her station arrives (not 'resident')",
          f"Station & Role: {trade_M}" in SYS,
          next((ln for ln in SYS.splitlines() if "Station & Role" in ln), ""))

# ===========================================================================
# C. The dark, three-person parley, through the real turn
# ===========================================================================
print("\n--- C. the dark parley ---")
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
check("C0 the player's fort has a keep", keep_id is not None)

_d = datetime.date(1066, 12, 1)
NIGHT_DATE = min((_d + datetime.timedelta(days=i) for i in range(30)),
                 key=world_clock.moon_illum)
NIGHT_MIN = 23 * 60 + 30


def set_clock(d, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t", {"d": d, "t": int(minute)})
    ls.clear_caches()


room, room_fittings = None, []
for rid, in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->"
                 "(r:LocationNode) WHERE r.type = 'Room' RETURN r.id "
                 "ORDER BY r.id", {"s": keep_id}):
    role, kind, z, nm, bed = ls._room_meta(conn, rid)
    cls = ls.schedule_class(role, kind, nm, bedroom=bed)
    aperture, outdoor = ls.room_aperture(role, kind, z)
    if outdoor or aperture <= 0 or cls not in ("chamber", "common", "sacred"):
        continue
    fl = ls.room_lights(conn, rid)
    if any(ls.is_kept_fire(f[1]) for f in fl):
        continue
    lamps = [f for f in fl if ls.is_lightable(f[1])
             and not ls._LAMP_RE.search(f[1] or "")]
    if room is None or (lamps and not room_fittings):
        room, room_fittings = rid, lamps
    if room_fittings:
        break
check("C0 a keep room with no kept fire to darken", room is not None)
elsewhere = next((r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' AND r.id <> $room RETURN r.id ORDER BY r.id",
    {"s": keep_id, "room": room})), None)

# Two strangers to the lord: souls with a sheet, a name a stranger could say,
# an age, and no tie of blood to him.
fam_ids = set()
try:
    from db import bulk_reads
    fam_ids = set(bulk_reads.family_set(conn, pid, [c[0] for c in CAND]))
except Exception as _fx:
    print(f"  [setup] family set unavailable: {_fx}")
STRANGERS = []
for cid, nm, roles, dob, fname, fid in CAND:
    if cid in (S_ID, M_ID) or cid in fam_ids or not nk._name_pattern(nm):
        continue
    if not (16 <= age_on(dob, TODAY) <= 80):
        continue
    sheet_raw = rows("MATCH (c:Character {id: $i}) RETURN coalesce(c.soul, '')",
                     {"i": cid})[0][0]
    if not soul_mod.has_soul(sheet_raw):
        continue
    gv = given_of(nm)
    if len(gv) < 4 or any(gv.lower() == given_of(o[1]).lower()
                          for o in STRANGERS):
        continue
    STRANGERS.append((cid, nm, roles, dob))
    if len(STRANGERS) == 2:
        break
check("C0 two strangers with a sheet to stand in the dark", len(STRANGERS) == 2)
(A_ID, A_NAME, _ar, A_DOB), (B_ID, B_NAME, _br, B_DOB) = STRANGERS
A_GIVEN, B_GIVEN = given_of(A_NAME), given_of(B_NAME)
A_AGE, B_AGE = age_on(A_DOB, TODAY), age_on(B_DOB, TODAY)
print(f"  strangers: {A_NAME} ({A_AGE}), {B_NAME} ({B_AGE})")

# Set the stage: night at the new moon, the fittings out, the three of them in
# the room, everyone else next door.
set_clock(NIGHT_DATE, NIGHT_MIN)
for aid, _nm, _b in room_fittings:
    ls.set_asset_lit(conn, aid, False, by="player")
others = [c for c, r in list(main.character_locations.items())
          if r == room and c not in (pid, A_ID, B_ID)]
for c in others:
    main.character_locations[c] = elsewhere


def stand(cid, rid):
    srow = rows("MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode "
                "{id: $r}) WHERE s.type = 'Structure' RETURN s.id "
                "ORDER BY s.id", {"r": rid})
    move_engine.place_npc(cid, rid, anchor_id=(srow[0][0] if srow else rid))


for c in (pid, A_ID, B_ID):
    stand(c, room)
TODAY_C = de.date_of_abs(de.now_abs(conn))
A_AGE, B_AGE = age_on(A_DOB, TODAY_C), age_on(B_DOB, TODAY_C)


def strangers_again():
    """Every tie of name and fact between the lord and the two, cut; the dark's
    memory of who was named in it, forgotten."""
    for x in (A_ID, B_ID):
        wipe_name(pid, x)
        wipe_name(x, pid)
        wipe_facts(pid, x)
    with main._DARK_LOCK:
        main.dark_identified.clear()
        main.voice_heard.clear()
    main._DARK_VIEW["key"] = None


strangers_again()
view = main.player_dark_view(pid)
check("C0 the room is dark", view.get("dark") is True,
      f"light={view.get('light')}")
check("C0 the lord does not know either name",
      not nk.knows_name(conn, pid, A_ID) and not nk.knows_name(conn, pid, B_ID))
check("C0 both are shapes to him",
      main.masked_turn_name(pid, A_ID, A_NAME) == LABEL
      and main.masked_turn_name(pid, B_ID, B_NAME) == LABEL)


def structured(speech, beat=""):
    return {"thought": "t", "acts": [], "speech": speech, "beat": beat,
            "feelings": [], "mood": None, "voice": "normal",
            "leave_room": False, "order": None, "resolve": None,
            "order_response": None, "note_to_self": None,
            "stated_facts": {}, "change_clothing": None}


def talk():
    main.active_parley_members = {pid, A_ID, B_ID}
    main.turns_since_last_speech = {A_ID: 0, B_ID: 0}
    main.pending_join_requests = set()
    main.session_history = []
    main.parley_deferred_walks = {}
    main.parley_door_lingerers = set()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")


def cast():
    player, npcs = main._parley_cast(conn)
    npcs = [n for n in npcs if not main._sneak_hidden(player["id"], n["id"])]
    return player, npcs, {n["id"]: n for n in npcs}, [player] + npcs


def turn(winner_id, speech, *, beat="", path="chat", lord_says=""):
    """One NPC line through resolve_turn, called as the endpoint calls it."""
    player, npcs, npc_dict, allc = cast()
    fake = _Fake(structured(speech, beat))
    winner = npc_dict[winner_id]
    bid = {"bid": 10, "interrupt": False, "motive": "x"}
    if path == "chat":      # /api/chat: the lord spoke, the winner answers
        return parley_turn.resolve_turn(
            main, conn, fake, player, npcs, npc_dict, allc, winner, bid,
            actor=player, source_text=lord_says, trade_side_effects=True,
            full_brackets=True, scan_prefix=lord_says,
            player_whisper_gate=True, sniff_acts=True, tag="chat")
    # /api/parley/interject (a yield, a cut-in) and its first word (opener):
    # nobody spoke first, the winner's is the only line.
    return parley_turn.resolve_turn(
        main, conn, fake, player, npcs, npc_dict, allc, winner, bid,
        actor=None, source_text="", trade_side_effects=False,
        full_brackets=True, scan_prefix="", player_whisper_gate=True,
        sniff_acts=False, tag=("opener" if path == "opener" else "interject"))


def learned(x):
    return fam.learned_facts(conn, pid, x)


def in_dark_roster(x):
    p = main.get_room_details()
    return next((n for n in p.get("npcs") or [] if n["id"] == x), None)


def path_case(label, path, speaker, name, given, age, other, other_name):
    strangers_again()
    talk()
    spoke = f"Well met. I am {given}, and I have seen {age} winters."
    t = turn(speaker, spoke, path=path,
             lord_says="Who are you, stranger, and how old?")
    check(f"C-{label} the turn spoke her line",
          given in ((t or {}).get("speech") or ""),
          f"speech={((t or {}).get('speech') or '')!r}")
    check(f"C-{label} the lord LEARNED THE NAME", nk.knows_name(conn, pid,
                                                                 speaker))
    check(f"C-{label} the lord LEARNED THE AGE", "age" in learned(speaker),
          f"facts={sorted(learned(speaker))}")
    check(f"C-{label} the shape stops being a shape on the turn label",
          main.masked_turn_name(pid, speaker, name) == name)
    check(f"C-{label} she is no longer unidentified",
          not main.identity_masked(pid, speaker))
    e = in_dark_roster(speaker) or {}
    check(f"C-{label} the next /api/room names her",
          e.get("unidentified") is False and e.get("name") == name,
          f"entry name={e.get('name')!r} unid={e.get('unidentified')}")
    check(f"C-{label} ...while the room is still dark and she a shape to the eye",
          e.get("silhouette") is True)
    check(f"C-{label} the OTHER stranger is still a shape",
          main.masked_turn_name(pid, other, other_name) == LABEL
          and not nk.knows_name(conn, pid, other)
          and "age" not in learned(other))


path_case("chat", "chat", A_ID, A_NAME, A_GIVEN, A_AGE, B_ID, B_NAME)
path_case("interject", "interject", B_ID, B_NAME, B_GIVEN, B_AGE, A_ID, A_NAME)
path_case("opener", "opener", A_ID, A_NAME, A_GIVEN, A_AGE, B_ID, B_NAME)

# --- negatives -------------------------------------------------------------
print("  [C-neg] what must teach nothing")
strangers_again()
talk()
turn(A_ID, "Well met, traveller. Mind the step.",
     beat=f"*{A_GIVEN} bows low, and says {A_NAME} is the name*")
check("C-neg a name ONLY inside a stage direction teaches nothing",
      not nk.knows_name(conn, pid, A_ID)
      and main.masked_turn_name(pid, A_ID, A_NAME) == LABEL)

strangers_again()
talk()
turn(A_ID, f"I am called Osbert, and I have seen {A_AGE + 9} winters.")
check("C-neg a name that is not hers teaches nothing",
      not nk.knows_name(conn, pid, A_ID)
      and main.masked_turn_name(pid, A_ID, A_NAME) == LABEL)
check("C-neg an age that is not hers teaches nothing",
      "age" not in learned(A_ID))

strangers_again()
talk()
turn(A_ID, "Well met, traveller. Who are you?",
     lord_says=f"You look about {A_AGE}, do you not, {A_GIVEN}?")
check("C-neg the LORD's own words teach no NPC fact (his 'you look "
      f"{A_AGE}' is not her saying so)", "age" not in learned(A_ID),
      f"facts={sorted(learned(A_ID))}")
check("C-neg ...though a name said aloud in the room IS heard "
      "(names travel by any mouth)", nk.knows_name(conn, pid, A_ID))

# --- the lines that do NOT run through resolve_turn -------------------------
# An armed verb's performance, a drama act, an intrusion's first words each
# voice an NPC without the turn's scans; name_knowledge.hear_line is the one
# door they now share.
print("  [C-lines] the paths with no resolve_turn behind them")


def path_lines(label, run, speaker, name, given, age):
    strangers_again()
    talk()
    fake = _Fake(structured(f"Well met. I am {given}, and I have seen "
                            f"{age} winters."))
    _was = main.ai_client
    main.ai_client = fake
    try:
        run()
    finally:
        main.ai_client = _was
    check(f"C-{label} the performance reached the model", len(fake.calls) >= 1,
          f"calls={len(fake.calls)}")
    check(f"C-{label} the lord LEARNED THE NAME", nk.knows_name(conn, pid,
                                                                 speaker))
    check(f"C-{label} the lord LEARNED THE AGE", "age" in learned(speaker),
          f"facts={sorted(learned(speaker))}")
    check(f"C-{label} the shape stops being a shape",
          main.masked_turn_name(pid, speaker, name) == name
          and not main.identity_masked(pid, speaker))


path_lines("drama-act",
           lambda: main.drama_act(main.DramaActRequest(
               verb="ask_around", npc_id=A_ID, event_id="")),
           A_ID, A_NAME, A_GIVEN, A_AGE)


def _armed():
    player, npcs, _nd, _allc = cast()
    return main._armed_intent_turn(
        {"verb": "ask_around", "npc_id": A_ID, "event_id": ""}, player, npcs,
        "What news, stranger?")


path_lines("armed-intent", _armed, A_ID, A_NAME, A_GIVEN, A_AGE)

# hear_line itself - the intrusion's door (that block lives inside the room
# payload and cannot be driven without a private home; the call is pinned by
# source below). A whisper reaches only its audience.
strangers_again()
talk()
player_, npcs_, _nd, _allc = cast()
nk.hear_line(conn, A_ID, f"I am {A_GIVEN}, and I have seen {A_AGE} winters.",
             _allc, de.now_abs(conn))
check("C-hear_line a line voiced to the room teaches the lord name and age",
      nk.knows_name(conn, pid, A_ID) and "age" in learned(A_ID))
strangers_again()
nk.hear_line(conn, A_ID, f"I am {A_GIVEN}, and I have seen {A_AGE} winters.",
             _allc, de.now_abs(conn), listeners=[B_ID])
check("C-hear_line a whisper to another teaches the lord nothing",
      not nk.knows_name(conn, pid, A_ID) and "age" not in learned(A_ID))
strangers_again()
nk.hear_line(conn, A_ID, f"*{A_GIVEN} bows, {A_AGE} winters old.*", _allc,
             de.now_abs(conn))
check("C-hear_line stage direction alone teaches nothing",
      not nk.knows_name(conn, pid, A_ID) and "age" not in learned(A_ID))

import inspect  # noqa: E402
for _label, _fn in (("intrusion (get_room_details)", main.get_room_details),
                    ("armed intent", main._armed_intent_turn),
                    ("drama act", main.drama_act)):
    check(f"C-pin the {_label} line is heard through name_knowledge.hear_line",
          "hear_line(" in inspect.getsource(_fn))

# --- the same name, said in the LIGHT, by the real turn ---------------------
strangers_again()
talk()
DAY_DATE = datetime.date(1066, 6, 21)
set_clock(DAY_DATE, 12 * 60)
ls.clear_caches()
main._DARK_VIEW["key"] = None
# Her age ON THIS DAY: A_AGE is the night's, and a birthday between the two
# dates makes it a year too old - the age scan rightly refuses a false claim.
DAY_AGE = age_on(A_DOB, DAY_DATE)
turn(A_ID, f"Well met. I am {A_GIVEN}, and I have seen {DAY_AGE} winters.")
check("C-day by day the same line teaches name and age alike",
      nk.knows_name(conn, pid, A_ID) and "age" in learned(A_ID),
      f"name={nk.knows_name(conn, pid, A_ID)} age_said={DAY_AGE} "
      f"facts={sorted(learned(A_ID))}")

# ---------------------------------------------------------------------------
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:\n  " + "\n  ".join(FAILED))
    sys.exit(1)
