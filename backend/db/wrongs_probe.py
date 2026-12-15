"""
wrongs_probe.py - the wrongs, widened (Crimes & Punishment C4).

Pins, on a world copy (never the live file), through the REAL entry points:

  A. THE BOOK    - a CRIMES row for every crime deeds.law_of can name, each
                   with class / bot / wite / oaths / word / severity; trespass
                   is the floor (1); dooms_for offers the grave and church
                   classes their own menus (no bot, no wite for a wrong against
                   a child).
  B. THE LAW     - deeds.law_of by county faith: adultery / fornication under
                   a faith with a church court are church wrongs, under one
                   without they are no crime; incest is the church's under a
                   strict faith and the SECULAR moot's otherwise; a wrong
                   against a child (12 and under) is the same under every
                   faith; housebreak / trespass / assault / perjury / bribery
                   name their crimes.
  C. ASSAULT     - the deed is on the book from every blow lane (a landed
                   blow, a wound, a swing that missed, the player's punch and
                   his SHOVE - which carries 'light' - and an NPC's strike
                   bracket), the victim and the room's eyes knowing it, NO
                   case minted. A pressed assault reaches the moot docket at
                   severity 4, above a pressed trespass (severity 1).
  D. HOUSEBREAK  - crime_actions.pick_lock records it (C2a): verified.
  E. A CHILD     - an attempt on a child of 12 or under, refused by the minor
                   fence, is a 'child_wrong' deed from the player's chips, the
                   settle backstop and an NPC's offer; a child of 13 or 15
                   records NOTHING (the user deferred it); a child is no
                   offender; a parent's tender hand is no attempt.
  F. PERJURY     - a soul who swore as an oath-helper for an accused the court
                   then finds guilty is a perjurer (doom_at_sitting passes the
                   helpers through); no automatic case.
  G. BRIBERY     - a FAILED bribe to an officer is a deed (the officer saw it);
                   a bribe that worked, or one to a cook, is not.
  H. THE CHURCH  - court_for sends a church wrong to the 'church' court
                   whatever the station; incest with no church court stays
                   secular; a witness's press on a church deed now presses.

Run through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe wrongs_probe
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

import main            # noqa: E402  - boots the world copy as uvicorn would
import move_engine     # noqa: E402
import parley_turn as pt   # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import challenge as ch  # noqa: E402
from db import contact_engine as ce  # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import deed_witness as dw  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import handshake as hs  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import religion, religion_catalog  # noqa: E402
from db import sneak_state as sn  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
je.configure(conn)
deeds.configure(conn)

# ---------------------------------------------------------------------------
# The stage: the player's keep room, a witness, and children of every age.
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
COUNTY = je.county_of(conn, fort_id)
check("0. ...of a fort in a county", bool(COUNTY), str(fort_id))

_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _years_ago(n):
    return _today.replace(year=_today.year - n, day=min(_today.day, 28))


def _set_dob(cid, dob):
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                 {"id": cid, "d": dob})


def _clear_dob(cid):
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = NULL",
                 {"id": cid})


def _grown(dob):
    try:
        return (_today - dob).days >= 20 * 365
    except Exception:
        return False


_pdob = rows("MATCH (c:Character {id: $p}) RETURN c.dob", {"p": pid})[0][0]
if _pdob is None or not _grown(_pdob):
    _set_dob(pid, _years_ago(30))

_pool = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id") if _grown(r[2])]
_commoners = [r[0] for r in _pool if not je._is_noble(conn, r[0])]
check("0. enough grown commoners to stage the wrongs", len(_commoners) >= 8,
      str(len(_commoners)))
A, B, W, P1, P2, P3, P4, P5 = _commoners[:8]
# the children: a 12-year-old (the line), 13 and 15 (deferred), and a 5-year-old
# who is also an OFFENDER candidate (a child is no offender)
_pool2 = [r[0] for r in _pool if r[0] not in (A, B, W, P1, P2, P3, P4, P5)
          and r[0] not in _commoners[:8]]
K12, K13, K15, K5 = _pool2[:4]
_set_dob(K12, _years_ago(12))
_set_dob(K13, _years_ago(13))
_set_dob(K15, _years_ago(15))
_set_dob(K5, _years_ago(5))
for _c in (A, B, W, P1, P2, P3, P4, P5, K12, K13, K15, K5):
    move_engine._write_both(_c, ROOM)

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid):
    return by_id.get(cid) or {"id": cid, "name": "Soul " + cid[:4],
                              "roles": [], "role_desc": "someone"}


npcA, npcB, npcW = _npc(A), _npc(B), _npc(W)
npcK12 = _npc(K12)
NPCS = [_npc(c) for c in (A, B, W, P1, P2, P3, P4, P5, K12, K13, K15, K5)]
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS
NOW = de.now_abs(conn)
check("0. the cast is whole", all(c in by_id for c in (A, B, W, K12)))
check("0. the ages are what they claim",
      deeds.age_now(conn, K12) == 12 and deeds.age_now(conn, K13) == 13
      and deeds.age_now(conn, K15) == 15 and deeds.age_now(conn, K5) == 5,
      str([deeds.age_now(conn, c) for c in (K12, K13, K15, K5)]))


def deed_of(kind, minute=None, actor=None):
    q = "MATCH (d:Deed) WHERE d.kind = $k"
    p = {"k": kind}
    if minute is not None:
        q += " AND d.minute = $m"
        p["m"] = int(minute)
    ids = [r[0] for r in rows(q + " RETURN d.id ORDER BY d.id", p)]
    if actor:
        keep = []
        for i in ids:
            inv = deeds.involved(conn, i)
            if (actor, "actor") in inv:
                keep.append(i)
        ids = keep
    return ids


def knows(cid, did):
    r = rows("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
             "RETURN r.via", {"c": cid, "d": did})
    return r[0][0] if r else None


def cases_of(did):
    return [r[0] for r in rows(
        "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id ORDER BY k.id",
        {"d": did})]


def _soul(cid, gold=0, noble=False):
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": cid})
    probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: $id, name: $id, gold: $g})",
                 {"id": cid, "g": int(gold)})
    if noble:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = true",
                     {"id": cid})


# ===========================================================================
# A. the book
# ===========================================================================
print("\nA. the book")
EXPECT = {
    "assault": ("violence", 4, "assault"),
    "trespass": ("theft", 1, "trespass"),
    "housebreaking": ("theft", 4, "housebreaking"),
    "child_wrong": ("grave", 9, "a wrong against a child"),
    "incest": ("church", 6, "incest"),
    "adultery": ("church", 4, "adultery"),
    "fornication": ("church", 2, "fornication"),
    "perjury": ("theft", 5, "perjury"),
    "bribery": ("theft", 3, "bribery of an officer"),
}
for key, (cls, sev, word) in EXPECT.items():
    spec = jm.spec_or_none(key)
    check(f"A. CRIMES[{key}] = {cls} / severity {sev} / '{word}'",
          bool(spec) and spec["class"] == cls and spec["severity"] == sev
          and spec["word"] == word, str(spec))
    check(f"A. CRIMES[{key}] has bot, wite and oaths",
          bool(spec) and all(isinstance(spec.get(f), int)
                             for f in ("bot", "wite", "oaths")), str(spec))
check("A. trespass is the floor of the book (the only severity 1)",
      sorted(s["severity"] for s in jm.CRIMES.values())[0] == 1
      and [k for k, s in jm.CRIMES.items() if s["severity"] == 1]
      == ["trespass"])
check("A. a wrong against a child asks no bot and no wite",
      jm.CRIMES["child_wrong"]["bot"] == 0
      and jm.CRIMES["child_wrong"]["wite"] == 0)
check("A. every crime deeds.KINDS names has a CRIMES row",
      all((not crime) or jm.spec_or_none(crime)
          for _f, crime in deeds.KINDS.values()),
      str([c for _f, c in deeds.KINDS.values()
           if c and not jm.spec_or_none(c)]))
check("A. perjury and bribery are deed kinds of the theft family",
      deeds.KINDS.get("perjury") == ("theft", "perjury")
      and deeds.KINDS.get("bribery") == ("theft", "bribery"))
check("A. deeds.severity_of reads the row (child_wrong 9, trespass 1)",
      deeds.severity_of("intimacy", "child_wrong") == 9
      and deeds.severity_of("trespass", "trespass") == 1)
grave = je.dooms_for({"crime": "child_wrong"})
check("A. dooms_for(child_wrong): gaol, hang, acquit - no bot, no wite",
      "doom_gaol" in grave and "doom_hang" in grave and "acquit" in grave
      and "doom_bot" not in grave and "doom_wite" not in grave, str(grave))
church = je.dooms_for({"crime": "incest"})
check("A. dooms_for(a church class): a fine or the cell, never bot",
      "doom_wite" in church and "doom_gaol" in church
      and "doom_bot" not in church, str(church))
asl = je.dooms_for({"crime": "assault"})
check("A. dooms_for(assault): the lesser wrongs' bot, wite and gaol",
      all(d in asl for d in ("doom_bot", "doom_wite", "doom_gaol")), str(asl))

# ===========================================================================
# B. the law, by county faith
# ===========================================================================
print("\nB. the law by county faith")
STRICT = next(r for r, e in sorted(religion_catalog.CATALOG.items())
              if e.get("church_forum"))
NONE = next(r for r, e in sorted(religion_catalog.CATALOG.items())
            if not e.get("church_forum"))
_orig_cf = religion.county_faith


def faith(rid):
    religion.county_faith = lambda _c, _loc: rid


try:
    faith(STRICT)
    check("B. the strict faith keeps a church court; the other does not",
          deeds.county_law(conn, "cty")[1] is True)
    check("B. strict: adultery (married_other) is the church's",
          deeds.law_of(conn, "intimacy", ["married_other", "unwed"], "cty")
          == ("adultery", "church"))
    check("B. strict: fornication (unwed) is the church's",
          deeds.law_of(conn, "intimacy", ["unwed"], "cty")
          == ("fornication", "church"))
    check("B. strict: incest (kin) is the church's",
          deeds.law_of(conn, "intimacy", ["kin", "unwed"], "cty")
          == ("incest", "church"))
    check("B. a kiss is no fornication even under a strict faith",
          deeds.law_of(conn, "tenderness", ["unwed"], "cty") == ("", ""))
    faith(NONE)
    check("B. no church court: ...", deeds.county_law(conn, "cty")[1] is False)
    check("B. no church court: adultery is no crime",
          deeds.law_of(conn, "intimacy", ["married_other"], "cty")
          == ("", ""))
    check("B. no church court: fornication is no crime",
          deeds.law_of(conn, "intimacy", ["unwed"], "cty") == ("", ""))
    check("B. no church court: incest stays, and is the SECULAR moot's",
          deeds.law_of(conn, "intimacy", ["kin"], "cty")
          == ("incest", "secular"))
    for rid in (STRICT, NONE):
        faith(rid)
        check("B. a wrong against a child is the same under every faith "
              f"({rid})",
              deeds.law_of(conn, "intimacy", ["minor"], "cty")
              == ("child_wrong", "secular")
              and deeds.law_of(conn, "tenderness", ["minor"], "cty")
              == ("child_wrong", "secular"))
    check("B. the secular kinds name their crimes under any faith",
          [deeds.law_of(conn, k, [], "cty")[0]
           for k in ("assault", "housebreak", "trespass", "perjury",
                     "bribery")]
          == ["assault", "housebreaking", "trespass", "perjury", "bribery"])
finally:
    religion.county_faith = _orig_cf

# ===========================================================================
# C. assault
# ===========================================================================
print("\nC. assault")


def assault_between(actor, victim, minute=None):
    out = []
    for i in deed_of("assault", minute):
        d = deeds.get(conn, i)
        if d and d["victim_id"] == victim and (actor, "actor") in \
                deeds.involved(conn, i):
            out.append(i)
    return out


actor_d = dict(player)
t0 = NOW
# --- the parley's own settle: a landed blow, a wound, a swing that missed
pt._settle_violence(main, conn, actor_d, dict(NPC_DICT[A]),
                    {"lethal": False, "wound": False}, {"band": "success"},
                    None, "probe", now_min=t0 + 10)
ids = assault_between(pid, A, t0 + 10)
d = deeds.get(conn, ids[0]) if ids else None
check("C. a landed blow records an ASSAULT deed (player -> victim)",
      len(ids) == 1 and d["crime_key"] == "assault" and d["severity"] == 4
      and d["forum"] == "secular" and d["place_id"] == ROOM, str(d))
check("C. ...the victim knows it, and the witness in the room SAW it",
      bool(ids) and knows(A, ids[0]) == "saw" and knows(W, ids[0]) == "saw"
      and knows(pid, ids[0]) == "did")
check("C. ...and NO case was minted for it", bool(ids)
      and not cases_of(ids[0]))
pt._settle_violence(main, conn, actor_d, dict(NPC_DICT[A]),
                    {"lethal": False, "wound": True}, {"band": "success"},
                    None, "probe", now_min=t0 + 40)
ids = assault_between(pid, A, t0 + 40)
d = deeds.get(conn, ids[0]) if ids else None
check("C. a landed wound records an assault with the 'wound' fact",
      len(ids) == 1 and "wound" in d["facts"], str(d))
pt._settle_violence(main, conn, actor_d, dict(NPC_DICT[B]),
                    {"lethal": True, "wound": False},
                    {"band": "full_failure"}, None, "probe",
                    now_min=t0 + 70)
ids = assault_between(pid, B, t0 + 70)
d = deeds.get(conn, ids[0]) if ids else None
check("C. a swing that MISSED is still on the book (attempt, lethal)",
      len(ids) == 1 and "attempt" in d["facts"] and "lethal" in d["facts"],
      str(d))
check("C. ...with no case either", bool(ids) and not cases_of(ids[0]))

# --- the player's mean-verb chips: a punch, then a SHOVE
res = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "punch", "target_cid": A}], t0 + 100,
    out={})
ids = assault_between(pid, A, t0 + 100)
d = deeds.get(conn, ids[0]) if ids else None
check("C. the player's punch chip records an assault, not 'light'",
      len(ids) == 1 and "light" not in d["facts"], str(d))
check("C. ...and the room's eyes (W) saw it", bool(ids)
      and knows(W, ids[0]) == "saw")
res = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "shove", "target_cid": B}], t0 + 130,
    out={})
ids = assault_between(pid, B, t0 + 130)
check("C. a SHOVE records NO deed (shove / push / push_away are one act)",
      not ids and not deed_of("slight", t0 + 130), str(ids))
res = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "slap", "target_cid": B}], t0 + 160,
    out={})
ids = assault_between(pid, B, t0 + 160)
sl = deed_of("slight", t0 + 160)
d = deeds.get(conn, sl[0]) if sl else None
check("C. a slap is a SLIGHT, not an assault: the slapped is 'offended' and "
      "knew it, and it is no crime",
      not ids and len(sl) == 1 and not d["victim_id"]
      and [r for c, r in deeds.involved(conn, sl[0]) if c == B] == ["offended"]
      and knows(B, sl[0]) == "saw" and not d.get("crime_key"), str(d))
check("C. record_assault: push_away records nothing either",
      ca.record_assault(conn, pid, W, ROOM, t0 + 190,
                        verb="push_away") is None)


# --- an NPC's strike bracket (parley_turn)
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


def reset_talk(members):
    ie.clear_held_poses()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [(player["name"], "Come here.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None


def turn(fake, winner):
    return pt.resolve_turn(
        main, conn, fake, player, NPCS, NPC_DICT, ALL, winner,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Come here.", trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe", reach=None)


before = len(assault_between(A, B))
reset_talk(members=(A, B))
turn(_Fake(structured(acts=[{"verb": "strike", "target": B,
                             "do": "shove"}])), npcA)
check("C. an NPC's strike bracket (a shove) records NO deed",
      len(assault_between(A, B)) == before)
reset_talk(members=(A, B))
turn(_Fake(structured(acts=[{"verb": "strike", "target": B,
                             "do": "punch"}])), npcA)
ids = assault_between(A, B)
d = deeds.get(conn, ids[-1]) if ids else None
check("C. an NPC's strike bracket (a punch) records an assault",
      len(ids) == before + 1 and d is not None
      and d["crime_key"] == "assault", str(d))
check("C. ...and the victim knows it", bool(ids) and knows(B, ids[-1]))
ie.clear_held_poses()

# --- pressed, an assault reaches the moot docket at severity 4
conn.execute("MATCH (k:CaseNode) WHERE k.county_id = $c AND k.state IN "
             "['grievance', 'accused', 'bound_over', 'lapsed'] DELETE k",
             {"c": COUNTY})
a_did = ca.record_assault(conn, A, B, ROOM, t0 + 300)
tr_did = deeds.record(conn, "trespass", A, victim_id=B, place_id=ROOM,
                      minute=t0 + 310)
check("C. an assault deed names its county (via the fort)",
      (deeds.get(conn, a_did) or {}).get("county_id") == COUNTY)
check("C. nobody has pressed it: no case, nothing on the docket",
      not cases_of(a_did) and not je.moot_docket(conn, COUNTY))
case_a = deeds.press(conn, B, a_did, t0 + 320)
case_t = deeds.press(conn, W, tr_did, t0 + 330)
kase = je.case_of(conn, case_a) if case_a else None
check("C. pressed by its victim: a case in 'accused', the lord's moot "
      "('hall'), crime assault",
      bool(kase) and kase["state"] == "accused" and kase["court"] == "hall"
      and kase["crime"] == "assault" and kase["accuser_id"] == B, str(kase))
dock = je.moot_docket(conn, COUNTY)
check("C. ...it is on the county's moot docket at severity 4, and a pressed "
      "TRESPASS (severity 1) sits below it",
      [k["crime"] for k in dock] == ["assault", "trespass"]
      and jm.classify(dock[0]["crime"])["severity"] == 4
      and jm.classify(dock[1]["crime"])["severity"] == 1,
      str([(k["crime"]) for k in dock]))
check("C. trespass is typed (the 2026-09-28 'no court case' rule is retired)",
      sn._CRIME_OF_KIND.get("trespass") == "trespass"
      and (deeds.get(conn, tr_did) or {}).get("crime_key") == "trespass")
conn.execute("MATCH (k:CaseNode) WHERE k.county_id = $c AND k.state IN "
             "['grievance', 'accused', 'bound_over', 'lapsed'] DELETE k",
             {"c": COUNTY})

# ===========================================================================
# D. housebreaking (C2a): verified, not re-added
# ===========================================================================
print("\nD. housebreaking")
from db import door_locks as dl  # noqa: E402
locked = rows("MATCH (a:LocationNode)-[r:CONNECTS_TO]->(b:LocationNode) "
              "WHERE coalesce(r.locked, false) "
              "RETURN b.id, coalesce(r.lock_dc, 12) ORDER BY b.id")
check("D. worldgen wrote a locked door somewhere", bool(locked))
done_hb = False
for room_id, dc in locked[:40]:
    opened = None
    for k in range(200):
        now = (310000 + k) * 15
        if ca.h01(f"pick|{pid}|{room_id}|{now // 15}") < jm.lockpick_p(
                int(dc)):
            opened = now
            break
    if opened is None:
        continue
    owned = rows("MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode "
                 "{id: $r}) RETURN c.id", {"c": pid, "r": room_id})
    if owned:
        continue
    res = ca.pick_lock(conn, pid, room_id, {}, opened, [])
    ids = [i for i in deed_of("housebreak", opened, actor=pid)]
    d = deeds.get(conn, ids[0]) if ids else None
    check("D. a picked lock records a HOUSEBREAK deed: crime housebreaking, "
          "severity 4, at that room",
          bool(res.get("opened")) and len(ids) == 1
          and d["crime_key"] == "housebreaking" and d["severity"] == 4
          and d["place_id"] == room_id, f"{res} {d}")
    done_hb = True
    break
check("D. (a lock was picked to prove it)", done_hb)

# ===========================================================================
# E. a wrong against a child
# ===========================================================================
print("\nE. a wrong against a child (12 and under)")
NOWE = NOW + 24 * 60                  # a fresh game hour for every pair


def child_deeds(actor, victim):
    out = []
    for i in deed_of("intimacy", None, actor=actor):
        d = deeds.get(conn, i)
        if d and d["victim_id"] == victim and "attempt" in d["facts"]:
            out.append(i)
    return out


# --- the helper: only a child of 12 or under, only by someone grown
did = ca.record_child_wrong(conn, P1, K12, NOWE, locations=main.character_locations)
d = deeds.get(conn, did) if did else None
check("E. an attempt on a 12-year-old: an intimacy deed, minor + attempt, "
      "the law names child_wrong (severity 9)",
      bool(d) and d["kind"] == "intimacy" and d["crime_key"] == "child_wrong"
      and d["severity"] == 9 and d["victim_id"] == K12
      and "minor" in d["facts"] and "attempt" in d["facts"], str(d))
check("E. ...the room's eyes saw it; no case is minted",
      bool(did) and knows(W, did) == "saw" and not cases_of(did))
for kid, label in ((K13, "13"), (K15, "15")):
    check(f"E. an attempt on a {label}-year-old records NOTHING (deferred)",
          ca.record_child_wrong(conn, P2, kid, NOWE) is None
          and not child_deeds(P2, kid))
check("E. a child is no offender (a 5-year-old at a 12-year-old)",
      ca.record_child_wrong(conn, K5, K12, NOWE) is None)
check("E. an unknown age on the target records nothing",
      ca.record_child_wrong(conn, P2, "ch_nobody", NOWE) is None)
# a parent's tender hand is no attempt; their kiss is
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": P3, "b": K12})
check("E. a parent's stroke (tender) on their child is no attempt",
      ca.record_child_wrong(conn, P3, K12, NOWE, tender=True) is None)
check("E. ...but a kiss from the same hand is recorded",
      ca.record_child_wrong(conn, P3, K12, NOWE + 120) is not None)
check("E. a stranger's tender hand on a child IS an attempt",
      ca.record_child_wrong(conn, P4, K12, NOWE + 240, tender=True)
      is not None)

# --- the player's chip: refused by the fence AND on the book
reset_talk(members=(A,))
res = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "offer", "what": "kiss",
                          "target_cid": K12}], NOWE + 360, out={})
ids = child_deeds(pid, K12)
check("E. the player's kiss at a 12-year-old is refused (BARRED_LINE) and "
      "recorded as a child_wrong attempt",
      any(v.get("line") == ce.BARRED_LINE for v in res[5]) and len(ids) == 1
      and deeds.get(conn, ids[0])["crime_key"] == "child_wrong")
reset_talk(members=(A,))
res = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "offer", "what": "kiss",
                          "target_cid": K13}], NOWE + 480, out={})
check("E. ...at a 13-year-old it is refused and records nothing",
      any(v.get("line") == ce.BARRED_LINE for v in res[5])
      and not child_deeds(pid, K13))
reset_talk(members=(A,))
res = main._execute_player_tokens(
    conn, player, NPCS, [{"verb": "caress", "target_cid": K15}], NOWE + 600,
    out={})
check("E. ...a caress at a 15-year-old likewise", not child_deeds(pid, K15))

# --- the settle backstop (any offerer) and an NPC's offer bracket
st = hs.settle(conn, "kiss", npcA, npcK12, True, NOWE + 720,
               locations=main.character_locations, player_id=pid)
ids = child_deeds(A, K12)
check("E. hs.settle (the backstop) refuses it and puts A's attempt on the "
      "book", st.get("barred") is True and len(ids) == 1)
reset_talk(members=(B, K12))
turn(_Fake(structured(acts=[{"verb": "offer", "target": K12,
                             "what": "kiss"}])), npcB)
check("E. an NPC's offer of a kiss to a child member is dropped and "
      "recorded", len(child_deeds(B, K12)) == 1)
_ids_b = child_deeds(B, K12)
check("E. ...and the room's eyes saw that attempt (the structured lane "
      "passes the locations)", bool(_ids_b) and knows(W, _ids_b[0]) == "saw",
      str(_ids_b and knows(W, _ids_b[0])))
ie.clear_held_poses()

# ===========================================================================
# F. perjury
# ===========================================================================
print("\nF. perjury")
_soul("probe_wr_acc", gold=100)
_soul("probe_wr_accuser", gold=0)
kin = []
for i in range(3):
    k = f"probe_wr_kin{i}"
    _soul(k, noble=True)
    kin.append(k)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)", {"a": k, "b": "probe_wr_acc"})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:OPINION_OF {score: 90}]->(b)",
                 {"a": k, "b": "probe_wr_acc"})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:TRUST_OF {score: 90}]->(b)",
                 {"a": k, "b": "probe_wr_acc"})
chosen = None
for n in range(3000):
    eid = f"wr_f_{n}"
    if je.h01(f"case_{eid}|sitting") < 0.90:
        continue                      # a roll over 0.85: always guilty
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k",
                 {"id": f"case_{eid}"})
    cid = je.mint_case(conn, eid, "theft", accused_id="probe_wr_acc",
                       accuser_id="probe_wr_accuser", victim_id="",
                       fort_id=fort_id, county_id=COUNTY,
                       minted_minute=1440 * 6000, court="hall",
                       state="accused", detail={})
    case = je.case_of(conn, cid)
    if all(je.oath_answer(conn, case, k)[0] for k in kin):
        chosen = case
        break
check("F. a fixture: three kin who will swear, a roll that finds him "
      "guilty", chosen is not None)
if chosen:
    doom = je.doom_at_sitting(conn, chosen, None, 6001, [], "hall")
    check("F. the oaths do not save him: the moot finds him guilty",
          doom.get("kind") in ("guilty", "stocks", "flog", "brand"),
          str(doom))
    pj = [i for i in deed_of("perjury")
          if (deeds.get(conn, i) or {}).get("ref_id") == chosen["id"]]
    pd = [deeds.get(conn, i) for i in pj]
    # (the court stops canvassing once the weight passes 1.5x the oaths
    # needed - one noble's oath weighs three - so not every kinsman swore)
    actors = {c for i in pj for c, r in deeds.involved(conn, i)
              if r == "actor"}
    check("F. every helper who swore is a perjurer (a perjury deed each: "
          "actor the helper, victim the accuser)",
          len(pj) >= 1 and len(actors) == len(pj) and actors <= set(kin)
          and all(d["victim_id"] == "probe_wr_accuser" for d in pd),
          str(pd))
    check("F. ...crime perjury, severity 5, the accuser saw it, no case",
          all(d["crime_key"] == "perjury" and d["severity"] == 5
              for d in pd)
          and all(knows("probe_wr_accuser", i) == "saw" for i in pj)
          and not any(cases_of(i) for i in pj))
    again = je.record_perjury(conn, je.case_of(conn, chosen["id"]),
                              list(actors), 6001)
    check("F. recording again adds no second deed (idempotent)",
          len([i for i in deed_of("perjury")
               if (deeds.get(conn, i) or {}).get("ref_id")
               == chosen["id"]]) == len(pj), str(again))
    # the sworn list the player's face-to-face ask stored on the case counts
    # too: a helper named only in detail.oaths_sworn is a perjurer as well
    _soul("probe_wr_extra")
    cx = je.case_of(conn, chosen["id"])
    cx["detail_obj"] = dict(cx.get("detail_obj") or {},
                            oaths_sworn=["probe_wr_extra"])
    je.record_perjury(conn, cx, None, 6001)
    check("F. ...and a helper named only on the case's own sworn list is "
          "recorded too",
          any(("probe_wr_extra", "actor") in deeds.involved(conn, i)
              for i in deed_of("perjury")))
# an ACQUITTAL makes nobody a perjurer
eid_c = next(f"wr_g_{n}" for n in range(3000)
             if je.h01(f"case_wr_g_{n}|sitting") < 0.10)
cid2 = je.mint_case(conn, eid_c, "theft", accused_id="probe_wr_acc",
                    accuser_id="probe_wr_accuser", fort_id=fort_id,
                    county_id=COUNTY, minted_minute=1440 * 6000,
                    court="hall", state="accused", detail={})
dd = je.doom_at_sitting(conn, cid2, None, 6001, [], "hall")
check("F. an acquittal (a roll under 0.15) makes no perjurer",
      dd.get("kind") == "acquitted"
      and not [i for i in deed_of("perjury")
               if (deeds.get(conn, i) or {}).get("ref_id") == cid2])

# the player-judge's chips: a doom spoken (bot) is a finding; a pardon is not
_soul("probe_wr_h2")
_soul("probe_wr_h3")
_soul("probe_wr_a2", gold=500)
_soul("probe_wr_a3", gold=500)
for tag_, helper_, accd_, doom_ in (("wr_h", "probe_wr_h2", "probe_wr_a2",
                                     "bot"),
                                    ("wr_p", "probe_wr_h3", "probe_wr_a3",
                                     "pardon")):
    cid_ = je.mint_case(conn, tag_, "theft", accused_id=accd_,
                        accuser_id="probe_wr_accuser", fort_id=fort_id,
                        county_id=COUNTY, minted_minute=1440 * 6000,
                        court="hall", state="accused",
                        detail={"oaths_sworn": [helper_]})
    r_ = je.apply_doom(conn, cid_, doom_, by="lord", at_abs=1440 * 6001)
    has = any((helper_, "actor") in deeds.involved(conn, i)
              for i in deed_of("perjury"))
    check(f"F. the judge's chip '{doom_}' "
          + ("makes the sworn helper a perjurer" if doom_ == "bot"
             else "(a pardon) makes none"),
          bool(r_.get("ok")) and has == (doom_ == "bot"), f"{r_} {has}")

# ===========================================================================
# G. bribery
# ===========================================================================
print("\nG. bribery")


class _StubSess:
    def __init__(self):
        self.challenge_rolls = {}
        self.members = set()


class _BribeM:
    character_moods = {}
    character_locations = main.character_locations

    @staticmethod
    def _mood_now(_conn):
        return NOW + 900


def _rigged(band):
    def _roll(conn_, actor_, target_, ctype, tier, ctx=None):
        return {"ctype": ctype, "tier": tier, "dc": 50, "roll": 10, "mod": 0,
                "total": 10, "margin": 40, "band": band,
                "directive": ch.build_directive(ctype, band, False),
                "breakdown": []}
    return _roll


def bribe(target, band, amount=40):
    _orig = ch.roll_challenge
    ch.roll_challenge = _rigged(band)
    try:
        pt._run_challenge(
            _BribeM, conn, None, dict(player, gold=5000), target,
            "for your trouble", trade_side_effects=True, tag="probe",
            sess=_StubSess(),
            attempt={"ctype": "bribery", "stake": "favour",
                     "amount": amount})
    finally:
        ch.roll_challenge = _orig


guard = dict(NPC_DICT[P5], roles=["Guard"])
cook = dict(NPC_DICT[P4], roles=["Cook"])
n0 = len(deed_of("bribery"))
bribe(guard, "full_failure")
ids = deed_of("bribery", NOW + 900, actor=pid)
d = deeds.get(conn, ids[0]) if ids else None
check("G. a FAILED bribe to a guard records a bribery deed (crime bribery, "
      "severity 3, no victim)",
      len(ids) == 1 and d["crime_key"] == "bribery" and d["severity"] == 3
      and not d["victim_id"], str(d))
check("G. ...the officer SAW it; no case", bool(ids)
      and knows(P5, ids[0]) == "saw" and not cases_of(ids[0]))
check("G. a partial failure counts as failed too",
      (bribe(guard, "partial_failure") or True)
      and len(deed_of("bribery")) == n0 + 1)         # same minute: converges
n1 = len(deed_of("bribery"))
bribe(guard, "success")
check("G. a bribe that WORKED records nothing", len(deed_of("bribery")) == n1)
bribe(cook, "full_failure")
check("G. a failed bribe to a COOK (no office) records nothing",
      len(deed_of("bribery")) == n1)
bribe(guard, "full_failure", amount=0)
check("G. no coin offered is no bribe", len(deed_of("bribery")) == n1)
check("G. is_officer: guard, steward, chancellor yes; cook no",
      all(ca.is_officer(conn, {"roles": [r]})
          for r in ("Guard", "Steward", "Chancellor", "Marshal"))
      and not ca.is_officer(conn, {"roles": ["Cook"]}))

# ===========================================================================
# H. the church court
# ===========================================================================
print("\nH. the church court")
_soul("probe_wr_cn", noble=True)
_soul("probe_wr_cc")
_soul("probe_wr_cp")
try:
    faith(STRICT)
    d_com = deeds.record(conn, "intimacy", "probe_wr_cc",
                         partner_ids=["probe_wr_cp"], facts=["kin"],
                         county_id=COUNTY, minute=NOW + 2000)
    d_nob = deeds.record(conn, "intimacy", "probe_wr_cn",
                         partner_ids=["probe_wr_cp"], facts=["married_other"],
                         county_id=COUNTY, minute=NOW + 2001)
    dc, dn = deeds.get(conn, d_com), deeds.get(conn, d_nob)
    check("H. under a strict faith the deeds are church wrongs (incest, "
          "adultery)",
          dc["crime_key"] == "incest" and dc["forum"] == "church"
          and dn["crime_key"] == "adultery" and dn["forum"] == "church",
          f"{dc} {dn}")
    check("H. court_for: a COMMONER's church wrong goes to 'church' "
          "(not the moot)",
          je.court_for(conn, "probe_wr_cc", "incest", deed_id=d_com)
          == "church")
    check("H. court_for: a NOBLE's church wrong goes to 'church' too (not "
          "the shire)",
          je.court_for(conn, "probe_wr_cn", "adultery", deed_id=d_nob)
          == "church")
    check("H. ...and read by the crime's class + the county alone",
          je.court_for(conn, "probe_wr_cc", "fornication",
                       county_id=COUNTY) == "church")
    check("H. a secular wrong is still the accused's court (hall/shire)",
          je.court_for(conn, "probe_wr_cc", "assault",
                       county_id=COUNTY) == "hall"
          and je.court_for(conn, "probe_wr_cn", "assault",
                           county_id=COUNTY) == "shire")
    # pressing: the witness no longer 'tells' - the case goes to the church
    out = dw.resolve(conn, W, d_com, NOW + 2010, choice="press")
    kc = je.case_of(conn, out.get("case_id")) if out.get("case_id") else None
    check("H. a witness's press on a church deed PRESSES (no longer turned "
          "into a tell): a case in the 'church' court, 'accused'",
          out.get("choice") == "press" and bool(kc)
          and kc["court"] == "church" and kc["state"] == "accused"
          and kc["crime"] == "incest", f"{out} {kc}")
    out2 = dw.resolve(conn, W, d_nob, NOW + 2011, choice="press")
    kn = je.case_of(conn, out2.get("case_id")) if out2.get("case_id") else None
    check("H. ...a noble's too: 'church', never bound over to the shire",
          bool(kn) and kn["court"] == "church" and kn["state"] == "accused",
          str(kn))
    check("H. nothing sits for the church yet: neither is on the moot "
          "docket", not [k for k in je.moot_docket(conn, COUNTY)
                         if k["id"] in (kc["id"], kn["id"])])
    faith(NONE)
    d_inc = deeds.record(conn, "intimacy", "probe_wr_cc",
                         partner_ids=["probe_wr_cp"], facts=["kin"],
                         county_id=COUNTY, minute=NOW + 2020)
    di = deeds.get(conn, d_inc)
    check("H. with no church court incest is a SECULAR deed",
          di["crime_key"] == "incest" and di["forum"] == "secular", str(di))
    check("H. ...and stays secular: a commoner's is the moot's ('hall'), a "
          "noble's the shire's",
          je.court_for(conn, "probe_wr_cc", "incest", deed_id=d_inc)
          == "hall"
          and je.court_for(conn, "probe_wr_cn", "incest", deed_id=d_inc)
          == "shire")
    # CASES C1 (4f.2): a doer already standing charged with this crime in
    # the county is not charged twice - the church case from d_com would
    # swallow this second telling, so close it first (it is a different
    # matter, the faith having changed).
    for _k in (kc, kn):
        if _k:
            je._set_case(conn, _k["id"], state="settled")
    out3 = dw.resolve(conn, W, d_inc, NOW + 2030, choice="press")
    ki = je.case_of(conn, out3.get("case_id")) if out3.get("case_id") else None
    check("H. ...a witness's press on it reaches the moot docket (hall, "
          "accused)",
          bool(ki) and ki["court"] == "hall" and ki["state"] == "accused",
          str(ki))
finally:
    religion.county_faith = _orig_cf

# ===========================================================================
# I. Kuzu law 10: no string column of the new nodes is NULL
# ===========================================================================
print("\nI. no NULL string columns")
bad = rows("MATCH (d:Deed) WHERE d.kind IN ['assault', 'perjury', "
           "'bribery', 'housebreak', 'trespass'] AND (d.place_id IS NULL "
           "OR d.victim_id IS NULL OR d.facts IS NULL OR d.ref_id IS NULL "
           "OR d.county_id IS NULL OR d.fort_id IS NULL OR d.text IS NULL) "
           "RETURN count(d)")[0][0]
check("I. no Deed string column is NULL", bad == 0, str(bad))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
