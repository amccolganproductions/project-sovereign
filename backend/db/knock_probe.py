"""
Knock probe — the knock and the across-the-door parley (doors epic WP5).

The user's decisions (2026-09-28):
  * a knock ends in one of three ways: the door is opened and a parley
    begins; a parley happens THROUGH the door; or plain "no answer" — the
    same words whether anyone was inside or not;
  * the OCCUPANT decides, knowing nothing of who knocks (no regard); a
    servant answers first if one is there, so the whole room does not pile
    into a parley; you do not know who it is until they speak (and you know
    the voice only if you have met);
  * no canned voice: nothing any character SAYS is a hard-coded string.

Pins, on the REAL paths (main.door_knock, main.post_parley_interject
{opener}, main.post_chat_turn, main.door_parley_open, the move hook via
main.travel_to_room, deed_menu, db/door_answer, main.generate_witness_reaction):

  K1  exactly one answerer; a servant before the room's owner before anyone;
      awake before asleep, and a sleeper who answers was woken;
  K2  an empty room and a silent answer give the identical response, and no
      parley;
  K3  a turned lock the answerer holds no key to never yields `open`;
  K4  open: the door stands open, the knock grant is set, the parley holds
      ONLY the partner, sight passes;
  K5  through_door: the door stays shut; the partner is sight- and
      identity-masked until they speak, and the player is masked to them
      until he speaks; their FIRST WORD comes through the opener lane, and
      the prompt that wrote it carried THE DOOR clause and a grammar with no
      body-reaching verb;
  K6  a roommate in the far room is never admitted, carded, bid or named;
  K7  /api/chat with the partner in the next room does not KeyError, the
      partner is no leaver on turn one, and she heard him before answering;
  K8  contact verbs are absent from the partner's menu while the door is
      shut (a hand across the sill, no hold, when it stands open); the
      player's own contact chip at her is refused with narration;
  K9  opening then shutting the door keeps what was heard;
  K10 walking away clears door_parley and the unseen mark (and the talk);
  K11 the witness understudy never speaks a hard-coded line.

The code review of 2026-09-28 added:
  K12 a failed open undoes the answerer's hand (no held_open, no unlock, no
      grant, nothing in the record);
  K13 a babe in arms or a small child never answers (db.ages.is_small_child);
  K14 only a door the player stands at can be knocked (400 otherwise);
  K15 by night the woken owner can open her own barred chamber: held_open
      beats the inferred night-bar, the door reads open, the grant is set.

Deterministic: the knock decision (door_answer.decide) and the dialogue
model (main.ai_client) are stubbed, so it runs offline, on a COPY of the
world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe knock_probe
"""
import datetime
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import act_engine  # noqa: E402
import move_engine  # noqa: E402
from db import door_answer  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import door_state as ds  # noqa: E402
from db import door_words  # noqa: E402
from db import deed_menu  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import light_state as ls  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import noble_travel  # noqa: E402
from db import sneak_state  # noqa: E402
from db import unseen  # noqa: E402
from db.household_generator import role_key_of  # noqa: E402

conn = main.conn
LOCS = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def blob_of(b):
    if isinstance(b, str):
        try:
            b = json.loads(b)
        except ValueError:
            b = {}
    return b if isinstance(b, dict) else {}


def now():
    return de.now_abs(conn)


def set_clock(d, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t", {"d": d, "t": int(minute)})
    try:
        ls.clear_caches()
    except Exception:
        pass
    main._DARK_VIEW["key"] = None


# Broad daylight: no night-bar, no dark room, no sleep hours in the law.
set_clock(datetime.date(1066, 6, 21), 11 * 60)

prow = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
            "RETURN c.id, c.name ORDER BY c.id")[0]
pid, pname = prow[0], prow[1]

# ---------------------------------------------------------------------------
# The stage: a chamber (B, the far room) off a corridor (A, where the player
# knocks), an unlocked door between, and a third room (C) off A to walk to.
# ---------------------------------------------------------------------------
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)  # a fresh world's keep is a shell
fort = noble_travel._fort_of(pid)
ROOMS = {}
for r_id, r_name, r_z, r_blob in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE s.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id, r.name, r.z_level, r.blob ORDER BY r.id", {"f": fort}):
    ROOMS[r_id] = {"name": r_name, "z": r_z or 0,
                   "role": blob_of(r_blob).get("room_role") or ""}


def nbrs(rid):
    g = dl._geo(conn, rid) or {"nbrs": {}}
    return g["nbrs"]


A = B = C = None
for rid in sorted(ROOMS):
    if ROOMS[rid]["role"] not in ("officer_chamber", "family_chamber",
                                  "lodging", "guest_chamber", "solar"):
        continue
    room_n = [(o, n) for o, n in nbrs(rid).items() if n["room"]]
    if len(room_n) != 1:
        continue
    o, n = room_n[0]
    if n["locked"] or ROOMS.get(o, {}).get("z") != ROOMS[rid]["z"]:
        continue
    # C: a room the player may simply walk into from A (the walk-away).
    third = [x for x, m in sorted(nbrs(o).items())
             if m["room"] and x not in (rid,) and x in ROOMS
             and not m["locked"]
             and ROOMS[x]["z"] == ROOMS[o]["z"]
             and dl.door_state(conn, {"id": pid}, x, now(), locations=LOCS,
                               from_room=o)[0]]
    if not third:
        continue
    A, B, C = o, rid, third[0]
    break
check("a chamber off a corridor, with a third room to walk to",
      A is not None, f"fort={fort}")
if A is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
print(f"[probe] A={ROOMS[A]['name']} B={ROOMS[B]['name']} "
      f"C={ROOMS[C]['name']}")

# The cast: enriched souls with full sheets (fetch_characters cannot see a
# placeholder, and minting needs the model).
# A fresh world writes its souls on first speech, so most are thin
# placeholders.  The cast is a fixture: where the world holds no written
# servant, write one (flip a placeholder servant to written, as the lazy
# enrichment lane does once it has spoken for them).
def _written_servants():
    return [r for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "RETURN c.id, c.roles ORDER BY c.id")
        if role_key_of(r[1]) in door_answer.SERVICE_KEYS]


if not _written_servants():
    for _cid, _roles in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) "
            "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
            "RETURN c.id, c.roles ORDER BY c.id"):
        if role_key_of(_roles) in door_answer.SERVICE_KEYS:
            conn.execute("MATCH (c:Character {id: $c}) "
                         "SET c.is_placeholder = false", {"c": _cid})
            break
_all_ids = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id")]
_p, _cast = main.fetch_characters(conn, scene_ids=set(_all_ids))
_cast = [n for n in _cast if not n.get("infant")]
BY_ID = {n["id"]: n for n in _cast}
servants = [n["id"] for n in _cast
            if role_key_of(n.get("roles")) in door_answer.SERVICE_KEYS]
others = [n["id"] for n in _cast if n["id"] not in servants]
check("the world holds an enriched servant and three others",
      bool(servants) and len(others) >= 3,
      f"servants={len(servants)} others={len(others)}")
SERVANT = servants[0]
OWNER, ROOMMATE, STRANGER = others[0], others[1], others[2]
NAME = {c: BY_ID[c]["name"] for c in (SERVANT, OWNER, ROOMMATE, STRANGER)}

# Clear B and A of everyone else; stand the player in A.
PARK = next((r for r in sorted(ROOMS) if r not in (A, B, C)), C)
for cid, rm in list(LOCS.items()):
    if cid != pid and rm in (A, B):
        move_engine._write_both(cid, PARK)
move_engine._write_both(pid, A)

# Who owns B, and who sleeps — pinned, so the ORDER is what is tested.
_orig_room_row = dl._room_row


def _room_row_owned(conn_, room_id):
    row = _orig_room_row(conn_, room_id)
    if row is not None and room_id == B:
        row = dict(row)
        row["blob"] = dict(row["blob"], owner_cids=[OWNER])
    return row


dl._room_row = _room_row_owned
ASLEEP = set()
_orig_observer = sneak_state._observer_state
sneak_state._observer_state = lambda m, h, d: {
    "asleep": m.get("cid") in ASLEEP, "on_watch": False,
    "traits": m.get("traits") or set()}

# The decision, stubbed: whatever DECISION says, and what it was told.
DECISION = {"answer": "silent", "seen": []}


def _decide(client, sit):
    DECISION["seen"].append(dict(sit))
    return DECISION["answer"]


door_answer.decide = _decide


# The dialogue model, stubbed: the structured turn answers with a spoken
# line and records what it was shown; every other call fails (its caller
# keeps its own fallback, as with the model down).
class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [types.SimpleNamespace(message=_Msg(c))]
        self.usage = None


class FakeClient:
    def __init__(self):
        self.turns = []
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        rf = kw.get("response_format") or {}
        name = (rf.get("json_schema") or {}).get("name")
        sysmsg = ((kw.get("messages") or [{}])[0] or {}).get("content", "")
        if not kw.get("stream") and (name == "turn" or (
                rf.get("type") == "json_object"
                and "SECTION" in (sysmsg or ""))):
            self.turns.append(kw)
            return _Resp(json.dumps({
                "thought": "", "acts": [], "speech": SPEECH["next"],
                "beat": "", "feelings": [], "mood": None, "voice": "normal",
                "leave_room": False, "order": None, "resolve": None,
                "order_response": None, "note_to_self": None,
                "stated_facts": {}, "change_clothing": None}))
        raise RuntimeError("probe: no model for this call")


SPEECH = {"next": "Who is there, at this door?"}
FAKE = FakeClient()
_orig_client = main.ai_client
main.ai_client = FAKE


# A thin answerer is written on the spot in play (door_knock mints them). The
# probe has no model, so mint as the cast fixture above does: flip the soul to
# written. Which room is B depends on how the master world booted, and in some
# boots B's owner is still a placeholder - without this K3/K10 heard silence.
def _mint_for_probe(conn_, cid):
    conn_.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
                  {"c": cid})


main.generate_placeholder_character_on_demand = _mint_for_probe


def knock():
    return main.door_knock(main.KnockRequest(room_id=B))


def reset_talk():
    """The ONE close, as a probe step (and a fresh transcript)."""
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    main._clear_parley_state()
    main.session_history.clear()
    main.witnessed_history.clear()
    main.summarized_characters.clear()
    ds.clear(conn, A, B)
    ds.set_state(conn, A, B, "shut", None, B, now(), until=now() + 600)
    dl._door_grants.pop((pid, B), None)
    unseen.clear()


def place(*cids):
    for cid in cids:
        move_engine._write_both(cid, B)


def clear_b():
    for cid, rm in list(LOCS.items()):
        if cid != pid and rm == B:
            move_engine._write_both(cid, PARK)
    # And anyone the door itself counts as inside (its roster is wider than
    # LOCS: a soul minted at the door in K3 can still stand on B's roll).
    for o in door_answer.occupants(conn, pid, B, LOCS, now()):
        move_engine._write_both(o["cid"], PARK)


try:
    # -----------------------------------------------------------------------
    # K1 — one answerer, in the right order.
    # -----------------------------------------------------------------------
    reset_talk()
    clear_b()
    place(SERVANT, OWNER, ROOMMATE)
    occ = door_answer.occupants(conn, pid, B, LOCS, now())
    pick = door_answer.pick_answerer(occ)
    check("K1 the occupants are the three placed in the far room",
          {o["cid"] for o in occ} == {SERVANT, OWNER, ROOMMATE},
          str([o["cid"] for o in occ]))
    check("K1 a servant answers before the owner",
          pick and pick["cid"] == SERVANT, str(pick and pick["cid"]))
    ASLEEP.clear()
    ASLEEP.add(SERVANT)
    pick = door_answer.pick_answerer(
        door_answer.occupants(conn, pid, B, LOCS, now()))
    check("K1 an awake owner answers before a sleeping servant",
          pick and pick["cid"] == OWNER, str(pick and pick["cid"]))
    ASLEEP.update({OWNER, ROOMMATE})
    DECISION["answer"] = "silent"
    DECISION["seen"].clear()
    r_all_asleep = knock()
    sit = DECISION["seen"][-1] if DECISION["seen"] else {}
    check("K1 with all asleep the servant is woken to answer",
          sit.get("woken") is True
          and NAME[SERVANT] in (sit.get("who") or ""), str(sit))
    ASLEEP.discard(OWNER)
    ASLEEP.discard(SERVANT)
    ASLEEP.add(ROOMMATE)
    pick = door_answer.pick_answerer(
        door_answer.occupants(conn, pid, B, LOCS, now()))
    check("K1 an owner before anyone else (servant aside)",
          door_answer.pick_answerer([o for o in door_answer.occupants(
              conn, pid, B, LOCS, now()) if o["cid"] != SERVANT])["cid"]
          == OWNER)
    ASLEEP.clear()
    # The decision is told who they are and where — nothing of the knocker.
    DECISION["seen"].clear()
    knock()
    sit = DECISION["seen"][-1] if DECISION["seen"] else {}
    _txt = door_words.knock_decision_user(
        who=sit.get("who", ""), room_name=sit.get("room_name", ""),
        hour_words=sit.get("hour_words", ""), doing=sit.get("doing"),
        woken=sit.get("woken", False), barred=sit.get("barred", False),
        can_open=sit.get("can_open", True))
    check("K1 the decision reads no regard and never the knocker",
          pname not in _txt and "opinion" not in _txt.lower()
          and "trust" not in _txt.lower(), _txt)
    reset_talk()

    # -----------------------------------------------------------------------
    # K2 — an empty room and a silence read the same.
    # -----------------------------------------------------------------------
    clear_b()
    r_empty = knock()
    place(SERVANT, OWNER)
    DECISION["answer"] = "silent"
    r_silent = knock()

    def _shape(r):
        return {k: v for k, v in r.items() if k not in ("time", "date")}

    check("K2 an empty room and a silent answer give the same response",
          _shape(r_empty) == _shape(r_silent),
          f"{_shape(r_empty)} vs {_shape(r_silent)}")
    check("K2 ...the no-answer narration, and no parley",
          r_empty["narration"] == door_words.NO_ANSWER_NARRATION
          and r_empty["answer"] == "silent"
          and not main.door_parley and not (
              set(main.active_parley_members) - {pid}))

    # -----------------------------------------------------------------------
    # K3 — a turned lock and no key: never `open`.
    # -----------------------------------------------------------------------
    reset_talk()
    _orig_facts = door_answer.door_facts_for
    door_answer.door_facts_for = lambda *a, **k: {
        "barred": False, "engaged": True, "keyed": False, "can_open": False}
    DECISION["answer"] = "open"
    try:
        r_lock = knock()
    finally:
        door_answer.door_facts_for = _orig_facts
    check("K3 a keyless answerer behind a turned lock answers through it",
          r_lock["answer"] == "through_door" and not r_lock["opened"],
          str(r_lock.get("answer")))
    reset_talk()

    # -----------------------------------------------------------------------
    # K4 — open.
    # -----------------------------------------------------------------------
    clear_b()
    place(SERVANT, ROOMMATE)
    DECISION["answer"] = "open"
    r_open = knock()
    t_open = now()
    check("K4 open: the answer is open, the partner the servant",
          r_open["answer"] == "open" and r_open["opened"]
          and (r_open.get("partner") or {}).get("id") == SERVANT,
          str({k: r_open.get(k) for k in ("answer", "opened", "partner")}))
    check("K4 ...the door truly stands open",
          dl.door_status(conn, A, B, t_open, locations=LOCS) == "open")
    check("K4 ...the knock grant is set",
          dl._door_grants.get((pid, B), -1) >= t_open)
    check("K4 ...the parley holds ONLY the partner",
          set(main.active_parley_members) == {pid, SERVANT},
          str(main.active_parley_members))
    check("K4 ...sight passes at the open door",
          not main.sight_masked(pid, SERVANT)
          and main.door_parley.get("door_open") is True)
    check("K4 ...and the chips may step him in",
          (r_open.get("door_parley") or {}).get("can_step_in") is True,
          str(r_open.get("door_parley")))
    reset_talk()

    # -----------------------------------------------------------------------
    # K5 — through the door.
    # -----------------------------------------------------------------------
    clear_b()
    place(SERVANT, ROOMMATE)
    DECISION["answer"] = "through_door"
    r_thr = knock()
    P = SERVANT
    check("K5 through_door: the answer, the partner, the door still shut",
          r_thr["answer"] == "through_door" and not r_thr["opened"]
          and dl.door_status(conn, A, B, now(), locations=LOCS) != "open")
    check("K5 ...the partner is unseen: sight masked",
          main.sight_masked(pid, P) and unseen.is_unseen(P))
    check("K5 ...and nameless until they speak",
          main.identity_masked(pid, P)
          and (r_thr.get("partner") or {}).get("name")
          == main.DARK_FIGURE_LABEL, str(r_thr.get("partner")))
    check("K5 ...and the door-parley state carries her masks for the "
          "client's darkSight",
          (r_thr.get("door_parley") or {}).get("unidentified") is True
          and (r_thr.get("door_parley") or {}).get("silhouette") is True,
          str(r_thr.get("door_parley")))
    pp0 = nk.perceived_player(conn, P, {"id": pid, "name": pname,
                                        "role_desc": "a noble"})
    check("K5 ...the player is masked to them until he speaks",
          pp0.get("unseen") is True and pname not in (pp0.get("label") or ""))

    # Their first word, through the opener lane.
    FAKE.turns.clear()
    SPEECH["next"] = "Who knocks?"
    op = main.post_parley_interject(main.InterjectRequest(opener=P))
    check("K5 the partner speaks FIRST through the opener lane",
          op.get("spoke") is True
          and (op.get("turn") or {}).get("winner_id") == P
          and "Who knocks" in ((op.get("turn") or {}).get("speech") or ""),
          str({k: op.get(k) for k in ("spoke", "why")}))
    check("K5 ...one dialogue call wrote it", len(FAKE.turns) == 1,
          str(len(FAKE.turns)))
    _prompt = "".join(m.get("content") or ""
                      for m in (FAKE.turns[-1].get("messages")
                                if FAKE.turns else []))
    check("K5 ...THE DOOR clause reached her prompt",
          "THE DOOR — you are speaking through the closed door of" in _prompt)
    check("K5 ...and it says she does not yet know who knocked",
          "Someone knocked, and you do not yet know who it is" in _prompt)
    check("K5 ...her scene is her OWN room",
          f"- Location: {main.scene_context.room_phrase(ROOMS[B]['name'])}"
          in _prompt)
    _rf = (FAKE.turns[-1].get("response_format") if FAKE.turns else {}) or {}
    _variants = ((((_rf.get("json_schema") or {}).get("schema") or {})
                  .get("properties") or {}).get("acts") or {}
                 ).get("items", {}).get("anyOf", [])
    _verbs = {((v.get("properties") or {}).get("verb") or {}).get("const")
              for v in _variants}
    check("K8 no body-reaching verb in her grammar through the shut door",
          bool(_verbs) and not (_verbs & {"touch", "strike", "offer", "give",
                                          "approach"}), str(sorted(
                                              v for v in _verbs if v)))
    check("K8 ...but the door itself is hers to work",
          "door" in _verbs)
    check("K5 her voice is noted as heard", unseen.heard_state(P).get(
        "voice") is True)

    # K6 — the roommate: never admitted, carded, bid or named.
    _pl, _cast_now = main._parley_cast(conn)
    _ids_now = {n["id"] for n in _cast_now}
    check("K6 the parley's cast holds the partner, not her roommate",
          P in _ids_now and ROOMMATE not in _ids_now, str(_ids_now))
    _pl2, _plain = main.fetch_characters(conn)
    check("K6 ...and the plain room read does not hold the partner",
          P not in {n["id"] for n in _plain})
    check("K6 ...the roommate is no member",
          ROOMMATE not in main.active_parley_members)
    check("K6 ...nor in the turn's bids",
          ROOMMATE not in ((op.get("turn") or {}).get("bids") or {}))

    # K7 — /api/chat with the partner in the next room.
    FAKE.turns.clear()
    SPEECH["next"] = "Ah. Then wait there a moment."
    main.summarized_characters.clear()
    try:
        ch = main.post_chat_turn(main.ChatRequest(
            message="It is I. Open up.", to_npc=P))
        _chat_ok = True
    except Exception as exc:
        ch, _chat_ok = {"error": str(exc)}, False
    check("K7 /api/chat with the partner next door does not raise",
          _chat_ok, str(ch)[:300])
    check("K7 ...she answered the turn",
          ((ch.get("turn") or {}).get("winner_id") == P), str(ch)[:300])
    check("K7 ...she is no leaver on turn one",
          P not in main.summarized_characters
          and P in main.active_parley_members)
    check("K7 ...she heard him before she answered",
          unseen.player_heard_by(P))
    _chat_prompt = "".join(m.get("content") or ""
                           for m in (FAKE.turns[-1].get("messages")
                                     if FAKE.turns else []))
    check("K7 ...and her prompt no longer says she has not heard him",
          "you do not yet know who it is" not in _chat_prompt
          and "THE DOOR — you are speaking through the closed door of"
          in _chat_prompt)
    check("K7 ...the reply names the door's state for the chips",
          isinstance(ch.get("door_parley"), dict)
          and ch["door_parley"].get("door_open") is False,
          str(ch.get("door_parley")))
    check("K7 the partner's witnessed record holds his words",
          any("Open up" in (t or "") for _s, t in
              (main.witnessed_history.get(P) or [])))

    # K8 — the player's own hand stops at the wood.
    kept, refused = main._door_filter_tokens(
        [{"verb": "offer", "what": "hug", "target_cid": P},
         {"verb": "punch", "target_cid": P},
         {"verb": "touch", "target_cid": P},
         {"verb": "sit", "target_id": "x"}], pid)
    check("K8 the player's contact chips at her are refused through a shut "
          "door, with narration",
          len(refused) == 3 and len(kept) == 1
          and all(v["outcome"] == "impossible"
                  and v["line"] == main.DOOR_SHUT_REFUSAL for v in refused))
    _menu_shut = deed_menu.build_deed_menu(
        conn, BY_ID[P], [BY_ID.get(pid) or {"id": pid, "name": pname,
                                            "roles": ["Player"]}],
        types.SimpleNamespace(members={pid, P}), locations=LOCS,
        across_door="shut")
    # bf1107d: 'give' is capped at the purse - the sill test needs a coin, on
    # any world (a servant may hold 0d).
    _menu_open = deed_menu.build_deed_menu(
        conn, dict(BY_ID[P], gold=max(1, int(BY_ID[P].get("gold") or 0))),
        [{"id": pid, "name": pname, "roles": ["Player"]}],
        types.SimpleNamespace(members={pid, P}), locations=LOCS,
        across_door="open")

    def _vset(menu):
        return {((v.get("properties") or {}).get("verb") or {}).get("const")
                for v in deed_menu.act_variants(menu)}

    check("K8 the menu: shut door — no touch/strike/offer/give/approach",
          not (_vset(_menu_shut) & {"touch", "strike", "offer", "give",
                                     "approach"}))
    check("K8 the menu: open door — a hand across the sill, no hold",
          {"touch", "give"} <= _vset(_menu_open)
          and not (_vset(_menu_open) & {"offer", "approach"}))
    check("K8 the menu lists the shared door on her side",
          any(d.get("room_id") == A for d in _menu_shut.get("doors") or []))

    # K9 — opening then shutting keeps what was heard.
    before = unseen.heard_state(P)
    ds.set_state(conn, A, B, "held_open", P, B, now(), until=now() + 30)
    main._door_parley_sync(conn)
    check("K9 the door opened: sight passes, the record kept",
          main.door_parley.get("door_open") is True
          and not main.sight_masked(pid, P)
          and unseen.heard_state(P).get("heard_player") is True
          and unseen.heard_state(P).get("voice") is True)
    check("K9 ...her opening it grants him leave to step in",
          dl._door_grants.get((pid, B), -1) >= now())
    ds.clear(conn, A, B)
    ds.set_state(conn, A, B, "shut", P, B, now(), until=now() + 600)
    main._door_parley_sync(conn)
    after = unseen.heard_state(P)
    check("K9 the door shut again: masked again",
          main.door_parley.get("door_open") is False
          and main.sight_masked(pid, P))
    check("K9 ...and nothing heard was forgotten",
          after.get("voice") is True and after.get("heard_player") is True
          and before.get("voice") is True, f"{before} -> {after}")
    check("K9 ...he still reads as heard to her",
          not nk.perceived_player(conn, P, {"id": pid, "name": pname,
                                            "role_desc": "a noble"}
                                  ).get("unseen"))

    # The player's own hand on the door (with leave to open it).
    dl._grant(pid, B, now())
    rop = main.door_parley_open()
    check("K9 the lord's 'Open the door' opens it through the act lane",
          rop.get("ok") is True
          and (rop.get("door_parley") or {}).get("door_open") is True,
          str(rop)[:300])

    # K10 — walking away ends it all.
    ds.clear(conn, A, B)
    ds.set_state(conn, A, B, "shut", P, B, now(), until=now() + 600)
    main._door_parley_sync(conn)
    # C is a room to walk into, not this test's subject: empty it, so a boot
    # that left its owner at home cannot turn the walk into a privacy knock.
    for cid, rm in list(LOCS.items()):
        if cid != pid and rm == C:
            move_engine._write_both(cid, PARK)
    try:
        main.travel_to_room(main.TravelRequest(room_id=C))
    except Exception as exc:
        print(f"[probe] travel raised: {exc}")
    check("K10 walking away clears door_parley",
          not main.door_parley)
    check("K10 ...and the unseen mark", not unseen.is_marked(P))
    check("K10 ...and the talk (the partner stayed behind)",
          P not in main.active_parley_members)
    move_engine._write_both(pid, A)
    reset_talk()

    # -----------------------------------------------------------------------
    # K11 — the witness understudy speaks no canned line.
    # -----------------------------------------------------------------------
    _pl_w = {"id": pid, "name": pname, "role_desc": "a noble"}
    _wit = {"name": "Probe Witness", "role_desc": "a guard"}
    rel0 = {"opinion": 0, "trust": 0, "fear": 0}
    cases = [
        ({"stern": True, "own_castle": False, "kind": "stealing"}, rel0,
         "raise_hue"),
        ({"stern": True}, rel0, "confront"),
        ({"rival": True}, rel0, "confront"),
        ({}, rel0, "challenge"),
    ]
    ok = True
    for rec, rel, want in cases:
        ch_, ln_ = main.generate_witness_reaction(None, _pl_w, _wit, rec, rel)
        if ch_ != want or ln_ is not None:
            ok = False
            print(f"   understudy {rec} -> {ch_!r}, {ln_!r}")
    check("K11 the understudy chooses as before and never speaks", ok)
    ch_, ln_ = main.generate_witness_reaction(
        None, _pl_w, _wit, {"own_castle": True},
        {"opinion": 0, "trust": 0, "fear": 40})
    check("K11 ...look_away is narration (third person), which may stand",
          ch_ == "look_away" and isinstance(ln_, str)
          and "Probe Witness" in ln_)

    class _WClient:
        def __init__(self):
            self.chat = types.SimpleNamespace(
                completions=types.SimpleNamespace(create=self._c))

        def _c(self, **kw):
            return _Resp(json.dumps({"choice": "look_away",
                                     "line": "She turns to the wall."}))

    ch_, ln_ = main.generate_witness_reaction(
        _WClient(), _pl_w, _wit, {"own_castle": False}, rel0)
    check("K11 a look_away overridden to a challenge carries no line",
          ch_ == "challenge" and ln_ is None, f"{ch_!r} {ln_!r}")

    # -----------------------------------------------------------------------
    # K12 — a failed open leaves nothing behind (doors review 2026-09-28):
    # the held_open, and a lock turned first, are put back as they were.
    # -----------------------------------------------------------------------
    reset_talk()
    clear_b()
    place(SERVANT)
    ASLEEP.clear()
    _kab = ds.door_key(conn, A, B)
    _before = ds._load(conn).get(_kab)
    _orig_status = main._door_parley_status
    _orig_facts12 = door_answer.door_facts_for
    _orig_perform = act_engine.perform_act

    def _perform12(conn_, actor, verb, **kw):
        # The unlock, for real on the overlay (the A|B door has no iron of
        # its own, so the act lane would refuse it): the key turns.
        if verb == "unlock_door":
            ds.set_lock(conn_, A, B, True, actor["id"], now())
            return {"ok": True, "history_line": "*The key turns.*"}
        return _orig_perform(conn_, actor, verb, **kw)

    main._door_parley_status = lambda *a, **k: "closed"
    door_answer.door_facts_for = lambda *a, **k: {
        "barred": False, "engaged": True, "keyed": True, "can_open": True}
    act_engine.perform_act = _perform12
    DECISION["answer"] = "open"
    try:
        r_fail = knock()
    finally:
        main._door_parley_status = _orig_status
        door_answer.door_facts_for = _orig_facts12
        act_engine.perform_act = _orig_perform
    _after = ds._load(conn).get(_kab)
    check("K12 a door that would not stand open degrades to through_door",
          r_fail["answer"] == "through_door" and not r_fail["opened"],
          str({k: r_fail.get(k) for k in ("answer", "opened")}))
    check("K12 ...and leaves no held_open and no unlock behind",
          _after == _before and not ds.lock_unlocked(conn, A, B),
          f"{_before} -> {_after}")
    check("K12 ...no knock grant",
          dl._door_grants.get((pid, B), -1) < now())
    check("K12 ...and nothing of the undone hand in the record",
          not any("key turns" in (t or "") or "pulls the door" in (t or "")
                  for _s, t in main.session_history),
          str(main.session_history))
    reset_talk()

    # -----------------------------------------------------------------------
    # K13 — a babe in arms or a small child never answers (db.ages).
    # -----------------------------------------------------------------------
    clear_b()
    _dob_row = rows("MATCH (c:Character {id: $id}) RETURN c.dob",
                    {"id": ROOMMATE})
    _orig_dob = _dob_row[0][0] if _dob_row else None
    _today = de.date_of_abs(now())
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                     {"id": ROOMMATE,
                      "d": _today.replace(year=_today.year - 1)})
        place(ROOMMATE)
        DECISION["answer"] = "open"
        DECISION["seen"].clear()
        r_babe = knock()
        check("K13 a room holding only a small child is silent",
              r_babe["answer"] == "silent"
              and r_babe["narration"] == door_words.NO_ANSWER_NARRATION
              and not DECISION["seen"] and not main.door_parley,
              str({k: r_babe.get(k) for k in ("answer", "narration")}))
        # The knock let a minute pass, and in some boots B's owner walks home
        # in it: the room must hold the child and the servant ONLY.
        for _cid, _rm in list(LOCS.items()):
            if _rm == B and _cid not in (pid, ROOMMATE):
                move_engine._write_both(_cid, PARK)
        place(SERVANT)
        pick = door_answer.pick_answerer(
            door_answer.occupants(conn, pid, B, LOCS, now()))
        check("K13 ...and beside a grown soul the child is never the one "
              "who answers",
              ROOMMATE not in {o["cid"] for o in door_answer.occupants(
                  conn, pid, B, LOCS, now())}
              and pick and pick["cid"] == SERVANT,
              str({"pick": pick and pick.get("cid"), "servant": SERVANT,
                   "in_b": [o["cid"] for o in door_answer.occupants(
                       conn, pid, B, LOCS, now())]}))
    finally:
        if _orig_dob is not None:
            conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                         {"id": ROOMMATE, "d": _orig_dob})
    reset_talk()

    # -----------------------------------------------------------------------
    # K14 — only a door the player stands at can be knocked.
    # -----------------------------------------------------------------------
    clear_b()
    move_engine._write_both(pid, A)
    _near = set(nbrs(A))
    FAR = next((r for r in sorted(ROOMS) if r != A and r not in _near), None)
    check("K14 (setup) a room that shares no door with the player's",
          FAR is not None)
    if FAR:
        _far_status = None
        try:
            main.door_knock(main.KnockRequest(room_id=FAR))
        except main.HTTPException as exc:
            _far_status = exc.status_code
        check("K14 a knock at a far room is refused 400", _far_status == 400,
              str(_far_status))
    check("K14 ...and the door he stands at still answers",
          knock().get("answer") == "silent")
    reset_talk()

    # -----------------------------------------------------------------------
    # K14b — L3562: a talk already LEFT (Take Leave keeps its transcript, the
    # mode back to solo) does not carry its words into the answerer's talk.
    # -----------------------------------------------------------------------
    clear_b()
    move_engine._write_both(pid, A)
    place(SERVANT)
    DECISION["answer"] = "through_door"
    _old_ln = ("Someone", "*The old talk's last word, L3562.*")
    main.session_history.append(_old_ln)
    main.witnessed_history.setdefault(SERVANT, []).append(_old_ln)
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    r_bleed = knock()
    check("K14b a knock after a talk left starts a clean transcript",
          r_bleed.get("answer") == "through_door"
          and _old_ln not in main.session_history
          and not any(_old_ln in v for v in main.witnessed_history.values()),
          f"{r_bleed.get('answer')} {main.session_history}")
    reset_talk()

    # -----------------------------------------------------------------------
    # K15 — BY NIGHT a knock can be answered by opening (doors review
    # 2026-09-28): the answerer's own held_open beats the INFERRED night-bar
    # of her own chamber, so the door reads open and the grant is set.
    # -----------------------------------------------------------------------
    set_clock(datetime.date(1066, 6, 21), 23 * 60 + 30)
    clear_b()
    place(OWNER)
    ASLEEP.clear()
    ASLEEP.add(OWNER)
    t_n = now()
    check("K15 (precondition) the owner abed inside: the door reads barred",
          dl.door_status(conn, A, B, t_n, locations=LOCS) == "barred",
          dl.door_status(conn, A, B, t_n, locations=LOCS))
    DECISION["answer"] = "open"
    r_night = knock()
    t_n = now()
    check("K15 by night the woken owner opens: the answer is open",
          r_night["answer"] == "open" and r_night["opened"]
          and (r_night.get("partner") or {}).get("id") == OWNER,
          str({k: r_night.get(k) for k in ("answer", "opened", "partner")}))
    check("K15 ...the door reads open",
          dl.door_status(conn, A, B, t_n, locations=LOCS) == "open")
    check("K15 ...the knock grant is set and passes the night-bar",
          dl._door_grants.get((pid, B), -1) >= t_n
          and dl.door_state(conn, {"id": pid}, B, t_n, locations=LOCS,
                            from_room=A)[0])
    ASLEEP.clear()
    reset_talk()
    set_clock(datetime.date(1066, 6, 21), 11 * 60)

    # -----------------------------------------------------------------------
    # TK1..TK6 — proactive town front-door knocks (Structure IDs, seeding,
    # inner/upstairs residents, locked house front door, Market 400, Keep).
    # -----------------------------------------------------------------------
    from db import generate_on_demand as god_tk
    trows = rows(
        "MATCH (s:LocationNode {type: 'Settlement'}) "
        "RETURN s.id, s.name ORDER BY s.id")
    TOWN_TK = trows[0][0] if trows else None
    check("TK0 (setup) world has a Settlement", TOWN_TK is not None)
    if TOWN_TK:
        tlay, _ = god_tk.ensure_layout_geometry(conn, TOWN_TK)
        tblds = (tlay or {}).get("buildings") or []
        shop_lot_idx = next(
            (i for i, b in enumerate(tblds)
             if not any(w in (b.get("name") or "").lower()
                        for w in ("market", "wall", "tower", "gate", "well", "church"))
             and b.get("plot_state") not in ("spare", "fallen", "burnt", "empty")),
            None)
        if shop_lot_idx is None:
            shop_lot_idx = next(
                (i for i, b in enumerate(tblds)
                 if not any(w in (b.get("name") or "").lower()
                            for w in ("market", "wall", "tower", "gate", "well"))
                 and b.get("plot_state") not in ("spare", "fallen", "burnt", "empty")),
                None)
        check("TK0 (setup) town has an enterable building lot",
              shop_lot_idx is not None)
        if shop_lot_idx is not None:
            shop_sid, _ = god_tk.materialize_single_lot(
                conn, TOWN_TK, shop_lot_idx, populate=True)
            ent_tk = move_engine.entrance_room_of(shop_sid)
            shop_rooms = [r[0] for r in rows(
                "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                {"s": shop_sid})]
            shop_chars = [r[0] for r in rows(
                "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                "WHERE coalesce(c.is_dead, false) = false "
                "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id",
                {"s": shop_sid})]
            if not shop_chars:
                conn.execute(
                    "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) "
                    "DELETE r", {"c": SERVANT})
                conn.execute(
                    "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                    "CREATE (c)-[:LOCATED_IN]->(s)",
                    {"c": SERVANT, "s": shop_sid})
                shop_chars = [SERVANT]
            move_engine._write_both(pid, TOWN_TK)
            for _c, _rm in list(LOCS.items()):
                if _rm in shop_rooms and _c != pid:
                    LOCS.pop(_c, None)
            # TK1: Structure ID resolution + unseeded daytime knock
            DECISION["answer"] = "open"
            r_tk1 = main.door_knock(main.KnockRequest(room_id=shop_sid))
            t_tk1 = now()
            p1_id = (r_tk1.get("partner") or {}).get("id")
            check("TK1 Structure ID resolves and seeds unvisited building",
                  r_tk1["answer"] == "open" and r_tk1["opened"] is True
                  and p1_id is not None
                  and dl._door_grants.get((pid, ent_tk), -1) >= t_tk1
                  and main.door_parley.get("room") == ent_tk,
                  str({k: r_tk1.get(k) for k in ("answer", "opened", "partner")}))
            reset_talk()

            # TK2: Nighttime upstairs / inner-room occupant fallback
            res_tk = shop_chars[0] if shop_chars else None
            _sleep_tk = rows(
                "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                "RETURN r.id", {"c": res_tk}) if res_tk else []
            _sleep_rid = _sleep_tk[0][0] if _sleep_tk else None
            upper_tk = (_sleep_rid if (_sleep_rid in shop_rooms and _sleep_rid != ent_tk)
                        else next((r for r in shop_rooms if r != ent_tk), None))
            if upper_tk and res_tk:
                set_clock(datetime.date(1066, 6, 21), 23 * 60 + 30)
                for _c, _rm in list(LOCS.items()):
                    if _rm in shop_rooms and _c != pid:
                        LOCS.pop(_c, None)
                for _sc_c in shop_chars:
                    LOCS[_sc_c] = upper_tk
                ASLEEP.clear()
                ASLEEP.update(shop_chars)
                DECISION["answer"] = "through_door"
                r_tk2 = main.door_knock(main.KnockRequest(room_id=shop_sid))
                p2_id = (r_tk2.get("partner") or {}).get("id")
                check("TK2 upstairs resident answers through_door and steps to entrance",
                      r_tk2["answer"] == "through_door"
                      and r_tk2["opened"] is False
                      and p2_id in shop_chars
                      and LOCS.get(p2_id) == ent_tk
                      and (r_tk2.get("door_parley") or {}).get("door_open") is False,
                      str({k: r_tk2.get(k) for k in ("answer", "opened", "partner")}))
                reset_talk()
                for _sc_c in shop_chars:
                    LOCS[_sc_c] = upper_tk
                DECISION["answer"] = "silent"
                r_tk2s = main.door_knock(main.KnockRequest(room_id=shop_sid))
                check("TK2 ...silent answer leaves upstairs resident in place",
                      r_tk2s["answer"] == "silent"
                      and r_tk2s["narration"] == door_words.NO_ANSWER_NARRATION
                      and all(LOCS.get(_sc_c) != ent_tk for _sc_c in shop_chars),
                      str({c: LOCS.get(c) for c in shop_chars}))
                ASLEEP.clear()
                reset_talk()
                set_clock(datetime.date(1066, 6, 21), 11 * 60)

            # TK3: Empty house -> identical NO_ANSWER_NARRATION, no parley
            empty_idx = next(
                (i for i, b in enumerate(tblds)
                 if i != shop_lot_idx
                 and not any(w in (b.get("name") or "").lower()
                             for w in ("market", "wall", "tower", "gate", "well"))
                 and b.get("plot_state") not in ("spare", "fallen", "burnt")),
                None)
            if empty_idx is not None:
                empty_sid, _ = god_tk.materialize_single_lot(
                    conn, TOWN_TK, empty_idx, populate=False)
                empty_rooms = [r[0] for r in rows(
                    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                    {"s": empty_sid})]
                for _ec, _erm in list(LOCS.items()):
                    if _erm in empty_rooms and _ec != pid:
                        LOCS[_ec] = PARK
                conn.execute(
                    "MATCH (c:Character)-[r:LOCATED_IN]->(s:LocationNode {id: $s}) "
                    "DELETE r", {"s": empty_sid})
                r_tk3 = main.door_knock(main.KnockRequest(room_id=empty_sid))
                check("TK3 empty house returns silent with NO_ANSWER_NARRATION",
                      r_tk3["answer"] == "silent"
                      and r_tk3["narration"] == door_words.NO_ANSWER_NARRATION
                      and r_tk3["partner"] is None and not main.door_parley,
                      str(r_tk3))

            # TK4: Locked legacy house front door
            def _set_front_lock(rid, tid, lk):
                conn.execute(
                    "MATCH (r:LocationNode {id: $r})-[e:CONNECTS_TO]->(t:LocationNode {id: $t}) "
                    "SET e.locked = $lk", {"r": rid, "t": tid, "lk": lk})
                conn.execute(
                    "MATCH (t:LocationNode {id: $t})-[e:CONNECTS_TO]->(r:LocationNode {id: $r}) "
                    "SET e.locked = $lk", {"r": rid, "t": tid, "lk": lk})

            _orig_lk = rows(
                "MATCH (r:LocationNode {id: $r})-[e:CONNECTS_TO]-(t:LocationNode {id: $t}) "
                "RETURN coalesce(e.locked, false)",
                {"r": ent_tk, "t": TOWN_TK})
            if _orig_lk:
                _was_lk = bool(_orig_lk[0][0])
                _set_front_lock(ent_tk, TOWN_TK, True)
                try:
                    for _sc_c in shop_chars:
                        LOCS[_sc_c] = ent_tk
                    DECISION["answer"] = "open"
                    r_tk4o = main.door_knock(main.KnockRequest(room_id=shop_sid))
                    check("TK4 locked house front door: resident holds key and opens",
                          r_tk4o["answer"] == "open" and r_tk4o["opened"] is True,
                          str(r_tk4o))
                    reset_talk()
                    _set_front_lock(ent_tk, TOWN_TK, True)
                    for _sc_c in shop_chars:
                        LOCS[_sc_c] = ent_tk
                    DECISION["answer"] = "through_door"
                    r_tk4t = main.door_knock(main.KnockRequest(room_id=shop_sid))
                    check("TK4 ...through_door leaves can_open=False for keyless player",
                          r_tk4t["answer"] == "through_door"
                          and (r_tk4t.get("door_parley") or {}).get("can_open") is False,
                          str(r_tk4t.get("door_parley")))
                    reset_talk()
                finally:
                    _set_front_lock(ent_tk, TOWN_TK, _was_lk)

            if upper_tk and res_tk:
                set_clock(datetime.date(1066, 6, 21), 23 * 60 + 30)

                # Find an unpopulated >=2-room building in town so seed_structure_presence
                # adds no residents to its entrance room during TK4b / TK4c / TK4d.
                fb_sid = fb_ent = fb_inner = None
                fb_rooms = []
                for _fi, _fb in enumerate(tblds):
                    if _fi == shop_lot_idx:
                        continue
                    if any(w in (_fb.get("name") or "").lower()
                           for w in ("market", "wall", "tower", "gate", "well", "church")):
                        continue
                    if _fb.get("plot_state") in ("spare", "fallen", "burnt"):
                        continue
                    _fsid, _ = god_tk.materialize_single_lot(
                        conn, TOWN_TK, _fi, populate=False)
                    _fent = move_engine.entrance_room_of(_fsid)
                    _frooms = [r[0] for r in rows(
                        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
                        {"s": _fsid})]
                    _fother = next((r for r in _frooms if r != _fent), None)
                    if _fent and _fother:
                        fb_sid, fb_ent, fb_inner, fb_rooms = _fsid, _fent, _fother, _frooms
                        break
                if fb_sid:
                    conn.execute(
                        "MATCH (c:Character)-[r:LOCATED_IN]->(s:LocationNode {id: $s}) "
                        "DELETE r", {"s": fb_sid})
                    # TK4b: Shut-in non-keyholder behind locked interior door -> silent & LOCS unchanged
                    for _c, _rm in list(LOCS.items()):
                        if _rm in fb_rooms and _c != pid:
                            LOCS.pop(_c, None)
                    LOCS[STRANGER] = fb_inner
                    _up_edges = rows(
                        "MATCH (r:LocationNode {id: $u})-[e:CONNECTS_TO]-(o:LocationNode) "
                        "RETURN o.id, coalesce(e.locked, false) ORDER BY o.id", {"u": fb_inner})
                    _orig_up_lk = {}
                    for _oid, _lk in _up_edges:
                        if _oid not in _orig_up_lk:
                            _orig_up_lk[_oid] = bool(_lk)
                        _set_front_lock(fb_inner, _oid, True)
                    dl.reset_memos()
                    try:
                        _is_shut = dl.shut_in(conn, STRANGER, fb_inner, now(), locations=LOCS)
                        DECISION["answer"] = "open"
                        r_shut = main.door_knock(main.KnockRequest(room_id=fb_sid))
                        check("TK4b shut-in non-keyholder behind locked interior door stays silent and unmoved",
                              _is_shut and r_shut["answer"] == "silent"
                              and LOCS.get(STRANGER) == fb_inner and not main.door_parley,
                              f"shut={_is_shut} ans={r_shut.get('answer')} loc={LOCS.get(STRANGER)}")
                    finally:
                        for _oid, _lk in _orig_up_lk.items():
                            _set_front_lock(fb_inner, _oid, _lk)
                        dl.reset_memos()
                        LOCS[STRANGER] = PARK
                        reset_talk()

                    # TK4c: Confined inner occupant (confined_among) -> silent & LOCS unchanged
                    from db import holy_day as hd_tk, justice_engine as je_tk
                    je_tk.ensure_schema(conn)
                    for _c, _rm in list(LOCS.items()):
                        if _rm in fb_rooms and _c != pid:
                            LOCS.pop(_c, None)
                    LOCS[STRANGER] = fb_inner
                    _prev_gaol = rows(
                        "MATCH (c:Character {id: $c}) RETURN coalesce(c.gaoled_until_day, 0)",
                        {"c": STRANGER})[0][0]
                    conn.execute(
                        "MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 999999",
                        {"c": STRANGER})
                    try:
                        _is_conf = STRANGER in hd_tk.confined_among(conn, [STRANGER])
                        DECISION["answer"] = "open"
                        r_conf = main.door_knock(main.KnockRequest(room_id=fb_sid))
                        check("TK4c confined inner occupant cannot answer and stays in upper room",
                              _is_conf and r_conf["answer"] == "silent"
                              and LOCS.get(STRANGER) == fb_inner and not main.door_parley,
                              f"conf={_is_conf} ans={r_conf.get('answer')} loc={LOCS.get(STRANGER)}")
                    finally:
                        conn.execute(
                            "MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $g",
                            {"c": STRANGER, "g": int(_prev_gaol or 0)})
                        LOCS[STRANGER] = PARK
                        reset_talk()

                    # TK4d: Unminted inner placeholder when mint fails -> silent & LOCS stays in inner room
                    from db import placeholder_generator as pgen_tk
                    _ph_tk = "ch_probe_tk_unminted"
                    pgen_tk.insert_placeholder_char(
                        conn, _ph_tk, "Giles Apprentice", datetime.date(1042, 1, 1),
                        "Male", roles=["Apprentice"])
                    for _c, _rm in list(LOCS.items()):
                        if _rm in fb_rooms and _c != pid:
                            LOCS.pop(_c, None)
                    LOCS[_ph_tk] = fb_inner
                    _orig_mint_fn = main.generate_placeholder_character_on_demand
                    main.generate_placeholder_character_on_demand = lambda c, cid_: None
                    try:
                        DECISION["answer"] = "through_door"
                        r_mint = main.door_knock(main.KnockRequest(room_id=fb_sid))
                        check("TK4d failed mint of inner placeholder returns silent without moving LOCS",
                              r_mint["answer"] == "silent"
                              and LOCS.get(_ph_tk) == fb_inner and not main.door_parley,
                              f"ans={r_mint.get('answer')} loc={LOCS.get(_ph_tk)}")
                    finally:
                        main.generate_placeholder_character_on_demand = _orig_mint_fn
                        LOCS.pop(_ph_tk, None)
                        conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": _ph_tk})
                        reset_talk()

                # TK4e & TK4f: 3+-room interior reachability (non-placeholder STRANGER, unlocked front door)
                for _fi, _fb in enumerate(tblds):
                    if _fi == shop_lot_idx or _fb.get("plot_state") in ("spare", "fallen", "burnt") or any(w in (_fb.get("name") or "").lower() for w in ("market", "wall", "tower", "gate", "well", "church")):
                        continue
                    _fsid, _ = god_tk.materialize_single_lot(conn, TOWN_TK, _fi, populate=False)
                    _fent = move_engine.entrance_room_of(_fsid)
                    _frooms = [r[0] for r in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": _fsid})]
                    _pair = next(((b, a) for a, ir, _ in dl._room_exits(conn, _fent) if ir and a in _frooms
                                  for b, ir2, lk2 in dl._room_exits(conn, a) if ir2 and not lk2 and b in _frooms and b not in (_fent, a)), None) if _fent else None
                    if not _pair:
                        continue
                    conn.execute("MATCH (c:Character)-[r:LOCATED_IN]->(s:LocationNode {id: $s}) DELETE r", {"s": _fsid})
                    for _c, _rm in list(LOCS.items()):
                        if _rm in _frooms and _c != pid:
                            LOCS.pop(_c, None)
                    _ent_nbrs = [(o, lk) for o, ir, lk in dl._room_exits(conn, _fent) if ir and o in _frooms]
                    _flk = any(lk for o, _, lk in dl._room_exits(conn, _fent) if o == TOWN_TK)
                    try:
                        _set_front_lock(_fent, TOWN_TK, False)
                        for _o, _ in _ent_nbrs:
                            _set_front_lock(_fent, _o, True)
                        dl.reset_memos()
                        LOCS[STRANGER], DECISION["answer"] = _pair[0], "open"
                        r_4e = main.door_knock(main.KnockRequest(room_id=_fsid))
                        check("TK4e locked interior door blocks non-placeholder with unlocked front door", r_4e["answer"] == "silent" and LOCS.get(STRANGER) == _pair[0] and not main.door_parley, str(r_4e))
                        for _o, _lk in _ent_nbrs:
                            _set_front_lock(_fent, _o, _lk)
                            ds.set_state(conn, _fent, _o, "bolted", pid, _fent, now())
                        dl.reset_memos()
                        LOCS[STRANGER], DECISION["answer"] = _pair[1], "open"
                        r_4f = main.door_knock(main.KnockRequest(room_id=_fsid))
                        check("TK4f bolted interior door from entrance blocks non-placeholder", r_4f["answer"] == "silent" and LOCS.get(STRANGER) == _pair[1] and not main.door_parley, str(r_4f))
                    finally:
                        for _o, _lk in _ent_nbrs:
                            _set_front_lock(_fent, _o, _lk)
                            ds.clear(conn, _fent, _o)
                        _set_front_lock(_fent, TOWN_TK, _flk)
                        dl.reset_memos()
                        LOCS[STRANGER] = PARK
                        reset_talk()
                    break

                set_clock(datetime.date(1066, 6, 21), 11 * 60)

        # TK5: Market Square (open-air Market Ground) rejected 400
        mkt_idx = next(
            (i for i, b in enumerate(tblds)
             if "market" in (b.get("name") or "").lower()
             and "fish" not in (b.get("name") or "").lower()),
            None)
        if mkt_idx is not None:
            mkt_sid, _ = god_tk.materialize_single_lot(
                conn, TOWN_TK, mkt_idx, populate=False)
            mkt_status = None
            try:
                main.door_knock(main.KnockRequest(room_id=mkt_sid))
            except main.HTTPException as exc:
                mkt_status = exc.status_code
            check("TK5 open-air Market Square knock rejected with 400",
                  mkt_status == 400, str(mkt_status))

        # TK6: town_castle Keep from town street
        tc_pair = None
        for t_id, _t_name in trows:
            lk = move_engine.castle_link(t_id)
            if lk and lk.get("fort_id"):
                ks = rows(
                    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                    "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
                    {"f": lk["fort_id"]})
                if ks:
                    tc_pair = (t_id, ks[0][0])
                    break
        if tc_pair:
            tc_town, tc_keep = tc_pair
            god_tk.ensure_structure_interior(conn, tc_keep)
            move_engine._write_both(pid, tc_town)
            DECISION["answer"] = "silent"
            r_tk6 = main.door_knock(main.KnockRequest(room_id=tc_keep))
            check("TK6 town_castle Keep from town street is accepted (not 400)",
                  isinstance(r_tk6, dict) and r_tk6.get("status") == "ok",
                  str(r_tk6))
            reset_talk()

    move_engine._write_both(pid, A)
finally:
    dl._room_row = _orig_room_row
    sneak_state._observer_state = _orig_observer
    main.ai_client = _orig_client

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
sys.exit(1 if FAILED else 0)
