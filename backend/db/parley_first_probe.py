"""
Parley-first probe - THE PLAYER'S PARLEY TAKES PRIORITY OVER SCHEDULE (10-06).

The 10-05 late session, two incidents, one rule ("NPCs should feel like real
role-playing players"):

  A. Morag of Merecombe was walked out of the lord's talk for the council. The
     calendar called the table half an hour ahead, council_session.summon gave
     every councillor an order and a walk - she was in the lord's parley and
     got both - and the chat door pruned her mid-sentence.
  B. Nesta Potter, wanting to be away from the lord, answered with the acts
     [withdraw, go p9]. The turn turned her departure into a "Follow to Great
     Hall" chip for the lord; he declined it, nothing was armed so nothing was
     cancelled, the close sent her to her rota room instead of the place she
     named, and the valet shadow stood her back at his elbow fifteen minutes
     later.

Pins:
  A1  a councillor in the player's parley is not summoned: no order, no walk,
      no move - and she is FILED in the sitting's detail
  A2  the filing waits while the talk lasts, and sends her the moment the talk
      closes (or she walks out of it of her own will) if the sitting is on
  A3  a sitting that has risen drops the filing
  A4  the lord's OWN act (convene) still summons whoever he names
  A5  the hall-clearing does not turn a soul out of the room her talk with
      the lord is held in
  A6  the idle log credits an author-less order to the council, not the lord
  B1  withdraw + go in the player's parley is a SOLO departure: no lead chip,
      she leaves the circle through the one door and WALKS to the named place
  B2  ...she is remembered: a self-avoid of the room, a word to herself for the
      place, and (an attendant) a respite from the valet shadow
  B3  an explicit `lead` act is still an OFFER (chip, she stays), the offer is
      filed, and declining it sends her on her own walk to the place she named
  B4  a stale offer is not honoured by a decline
  B5  depart_after_parley takes the named place before the rota
  B6  the valet shadow skips an attendant on respite, and resumes when it ends
  B7  the self-avoid keeps the castle pass from routing her back into the
      room he stands in - and only while he stands there; the lord's word
      outranks it
  B8  ringing for her (page_attend) and any order from another hand end both
  B9  prose arms no walk, no tail and no whisper (the lead-agreement,
      follow-agreement and whisper sniffers are REMOVED, 2026-10-06; each
      negative on the json_object fallback lane is paired with the structured
      channel's positive control: a `lead` act, a `follow` act, the `voice` key)

Offline, deterministic: the LLM is a fake that returns canned structured JSON.
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe parley_first_probe
"""
import json
import os
import random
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
import tick_engine     # noqa: E402
from db import council_engine as ce      # noqa: E402
from db import council_session as cs     # noqa: E402
from db import deed_menu                 # noqa: E402
from db import drama_engine as de        # noqa: E402
from db import idle_engine as ie         # noqa: E402
from db import order_engine as oe        # noqa: E402
from db import probe_harness             # noqa: E402
from db import valet_engine as ve        # noqa: E402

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


probe_harness.assert_single_identity()
conn = main.conn
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id")[0]

# --- THE STAGE ---------------------------------------------------------------
# Off the road, indoors, midday (no night bars), in the player's own fort.
conn.execute("MATCH (g:GameState) SET g.journeys = ''")
try:
    from db import fresh_fixtures
    fresh_fixtures.materialize_player_fort(main.conn)  # a fresh world's keep is a shell
    main.seat_lord_indoors(conn)
except Exception as _sx:
    print(f"  [setup] seat_lord_indoors skipped: {_sx}")
fort = ie.fort_of_room(conn, main.character_locations.get(pid))
if not fort:
    from db import noble_travel
    fort = noble_travel._fort_of(pid)
check("0a the player's fort is resolvable", bool(fort))

ce.ensure_council(conn, pid)
hall = cs.council_room(conn, fort)
check("0b the castle has a council hall", bool(hall))
HALL, HALL_NAME = hall
seated, _excused = cs.attendees(conn, fort, pid)
check("0c a council can be seated (two or more)", len(seated) >= 2)

from db import sneak_state   # noqa: E402
ring = sorted(r for r in (sneak_state._adjacent_rooms(conn, HALL) or [])
              if r != HALL)
check("0d the hall has neighbours to stand in", len(ring) >= 1)
R0 = ring[0]
R1 = ring[1] if len(ring) > 1 else ring[0]
# Midday of a council-free minute: the clock is set per section.
MIDDAY = 12 * 60


def set_clock(minute_of_day):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minute_of_day)})


set_clock(MIDDAY)

# Two councillors who are not the player, and are grown enough to be seated.
M = seated[0]["cid"]
M_NAME = seated[0].get("name") or "the first councillor"
N = seated[1]["cid"]
N_NAME = seated[1].get("name") or "the second councillor"


def stand(cid, room):
    """Place a soul in a room the way main's dev placement does: live dict AND
    the persisted anchor at the parent STRUCTURE, so she stays on the fort's
    roster (a Room-level edge would make her a visitor - `fort_roster` reads
    Structure anchors)."""
    srow = rows("MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode "
                "{id: $r}) WHERE s.type = 'Structure' RETURN s.id "
                "ORDER BY s.id", {"r": room})
    anchor = srow[0][0] if srow else room
    move_engine.place_npc(cid, room, anchor_id=anchor)


def clean_soul(cid):
    ie._notes.pop(cid, None)
    try:
        oe.clear(conn, cid)
    except Exception:
        pass


def lords_talk(*members):
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = []
    main.parley_deferred_walks = {}
    main.parley_door_lingerers = set()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")


def end_talk():
    main._clear_parley_state()
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")


def lord_to(room):
    stand(pid, room)


# ===========================================================================
# A. The council does not pull a soul out of the lord's talk
# ===========================================================================
print("\n--- A. the calendar's summons and the lord's talk ---")
import datetime  # noqa: E402

today = de.date_of_abs(de.now_abs(conn))
council_day = next((today + datetime.timedelta(days=i) for i in range(0, 14)
                    if cs.is_council_day(today + datetime.timedelta(days=i))),
                   None)
check("A0 there is a council day within a fortnight", council_day is not None)
ev = cs.mint_sitting(conn, fort, pid, council_day)
check("A0 a sitting can be put on the calendar", bool(ev))
ev_row = rows("MATCH (e:EventNode {id: $i}) RETURN e.abs_minute, "
              "e.duration_min, e.room_id, e.room_name", {"i": ev})[0]
OPENS, DUR = int(ev_row[0]), int(ev_row[1] or 0)
HALL_EV, HALL_EV_NAME = ev_row[2], ev_row[3]
CALL_AT = OPENS - cs.CALL_LEAD_MIN


def sitting_detail():
    raw = rows("MATCH (e:EventNode {id: $i}) RETURN e.detail", {"i": ev})[0][0]
    return json.loads(raw or "{}")


def refile(det):
    conn.execute("MATCH (e:EventNode {id: $i}) SET e.detail = $d",
                 {"i": ev, "d": json.dumps(det)})


# The sitting as minted has not been called yet; make sure of it.
det0 = sitting_detail()
det0.pop("called", None)
det0.pop("deferred", None)
refile(det0)

clean_soul(M)
clean_soul(N)
end_talk()
lord_to(R0)
stand(M, R0)                      # M stands with the lord, in his talk
stand(N, R1)                      # N is elsewhere, free
# The call must be for these two only: a sitting's own seats are the roster
# (every councillor), so file the cast the probe controls.
det1 = sitting_detail()
det1["seats"] = [{"cid": M, "name": M_NAME}, {"cid": N, "name": N_NAME}]
refile(det1)

lords_talk(M)
now_a = CALL_AT
called = cs.call_the_table(conn, fort, now_a,
                           locations=main.character_locations)
check("A1 the calendar calls the table", bool(called))
check("A1 the soul in the lord's talk is DEFERRED, not called",
      M in (called or {}).get("deferred", []) and M not in
      ((called or {}).get("called") or []) + ((called or {}).get("already") or []))
check("A1 she has NO order (nothing to teleport her once the talk ends)",
      oe.active_order(conn, M, now_a) is None)
check("A1 she has NO legs (not walking, no goto note)",
      M not in ie.walking_cids() and not ie._note(M).get("goto"))
check("A1 she has not moved: the lord's talk keeps her where she stands",
      main.character_locations.get(M) == R0)
check("A1 the free councillor is summoned as ever (order + legs, or already "
      "there)",
      N in ((called or {}).get("called") or [])
      or N in ((called or {}).get("already") or [])
      or N in ((called or {}).get("stuck") or []))
check("A1 she is FILED in the sitting's own detail (it survives a reload)",
      any(r.get("cid") == M for r in sitting_detail().get("deferred", [])))
check("A1 ...and the table is flagged called, so a replay does not re-call it",
      sitting_detail().get("called") == int(now_a))

# Time passes with the talk still open: she stays where she is.
roster = de._load_roster(conn, fort) or []
for k in range(1, 6):
    ie._advance_gotos(conn, fort, main.character_locations, roster, pid, [],
                      now_a + k)
    cs.settle_deferred(conn, fort, now_a + k,
                       locations=main.character_locations)
check("A2 five minutes into the talk she is STILL in it, still in the room",
      main.character_locations.get(M) == R0 and M in main.active_parley_members)
check("A2 ...and still filed, still waiting",
      any(r.get("cid") == M for r in sitting_detail().get("deferred", [])))
check("A2 ...with no order and no walk written behind the lord's back",
      oe.active_order(conn, M, now_a + 5) is None
      and not ie._note(M).get("goto"))
# The castle pass's own order read agrees: no goto for her.
_g, _a = oe.orders_for_pass(conn, now_a + 5)
check("A2 the standing-order read has no goto for her", M not in _g)

# The talk ends (the lord's Take Leave).
end_talk()
sent = cs.settle_deferred(conn, fort, now_a + 6,
                          locations=main.character_locations)
check("A2 the moment the talk closes she is sent for the sitting",
      M in sent)
check("A2 ...with the council's hold written (a goto to the hall, no author)",
      (oe.active_order(conn, M, now_a + 6) or {}).get("room") == HALL_EV
      and not (oe.active_order(conn, M, now_a + 6) or {}).get("by"))
if main.character_locations.get(M) != HALL_EV:
    check("A2 ...and legs under it: she is walking, on her own feet",
          M in ie.walking_cids())
    for k in range(7, 60):
        if M not in ie.walking_cids():
            break
        ie._advance_gotos(conn, fort, main.character_locations, roster, pid,
                          [], now_a + k)
    check("A2 she gets there on her own feet",
          main.character_locations.get(M) == HALL_EV)
check("A2 the filing is spent", not sitting_detail().get("deferred"))

# A soul who walks OUT of the talk of her own will is sent too.
clean_soul(M)
lord_to(R0)
stand(M, R0)
det2 = sitting_detail()
det2["deferred"] = [{"cid": M, "name": M_NAME}]
refile(det2)
lords_talk(M)
cs.settle_deferred(conn, fort, now_a + 70, locations=main.character_locations)
check("A2b still in the talk: nothing sent",
      oe.active_order(conn, M, now_a + 70) is None
      and any(r.get("cid") == M for r in sitting_detail().get("deferred", [])))
main._withdraw_from_parley(M, "she took her leave", player={"id": pid,
                                                           "name": pname})
sent_b = cs.settle_deferred(conn, fort, now_a + 71,
                            locations=main.character_locations)
check("A2b she leaves the talk of her own will and is sent at once",
      M in sent_b and not sitting_detail().get("deferred"))

# The sitting has risen: the filing is dropped, nobody is sent.
clean_soul(M)
lord_to(R0)
stand(M, R0)
det3 = sitting_detail()
det3["deferred"] = [{"cid": M, "name": M_NAME}]
refile(det3)
end_talk()
sent_c = cs.settle_deferred(conn, fort, OPENS + DUR + 1,
                            locations=main.character_locations)
check("A3 a sitting that has risen sends nobody and drops the filing",
      not sent_c and not sitting_detail().get("deferred")
      and oe.active_order(conn, M, OPENS + DUR + 1) is None)

# The lord's OWN act: convene replaces the parley it finds.
clean_soul(M)
lord_to(R0)
stand(M, R0)
lords_talk(M)
out_own = cs.summon(conn, fort, [{"cid": M, "name": M_NAME}], HALL_EV,
                    HALL_EV_NAME, now_a + 80,
                    locations=main.character_locations, respect_parley=False)
check("A4 the lord's own convene still summons a soul in his talk",
      M in out_own.get("called", []) + out_own.get("already", [])
      and not out_own.get("deferred"))
check("A4 ...with the order written",
      (oe.active_order(conn, M, now_a + 80) or {}).get("room") == HALL_EV)
end_talk()
clean_soul(M)

# Hall clearing: a talk held IN the hall is not turned out of it.
P = next((m["cid"] for m in seated[2:]), None)
if P is None:
    P = next((c for c in (rows("MATCH (c:Character) WHERE "
                               "coalesce(c.is_placeholder, false) = false "
                               "AND NOT 'Player' IN c.roles RETURN c.id "
                               "ORDER BY c.id LIMIT 40"))
              if c[0] not in (M, N)), [None])[0]
if P:
    clean_soul(P)
    lord_to(HALL_EV)
    stand(P, HALL_EV)
    lords_talk(P)
    r_clear = cs.clear_the_hall(conn, fort, HALL_EV, {pid}, now_a + 90,
                                locations=main.character_locations)
    check("A5 a soul in the lord's talk is NOT turned out of the hall",
          P not in r_clear.get("sent", [])
          and main.character_locations.get(P) == HALL_EV)
    end_talk()
    r_clear2 = cs.clear_the_hall(conn, fort, HALL_EV, {pid}, now_a + 91,
                                 locations=main.character_locations)
    check("A5 ...and is turned out on the first tick after the talk lets go",
          P in r_clear2.get("sent", []))
    clean_soul(P)
else:
    check("A5 (no spare soul to stand in the hall)", False)
lord_to(R0)

# The idle log's wording.
d_goto = oe.obedience_decision({"name": "Morag of Merecombe"},
                               {"kind": "goto", "room_name": "Council Hall",
                                "by": ""})
check("A6 an author-less goto reads as answering the council's summons",
      d_goto["doing"] == "Morag of Merecombe answers the summons to the "
      "council — attending in the Council Hall.")
d_the = oe.obedience_decision({"name": "Morag of Merecombe"},
                              {"kind": "goto", "room_name": "The Council Hall",
                               "by": ""})
check("A6 ...and never 'in the The Council Hall'",
      "attending in the Council Hall." in d_the["doing"]
      and "The The" not in d_the["doing"] and "the The" not in d_the["doing"])
d_lord = oe.obedience_decision({"name": "Morag of Merecombe"},
                               {"kind": "goto", "room_name": "Solar",
                                "by": pid})
check("A6 the lord's own word is still the lord's word",
      "keeps to the lord's word" in d_lord["doing"])
d_av = oe.obedience_decision({"name": "Wat"},
                             {"kind": "avoid", "room_name": "Council Hall",
                              "by": ""})
check("A6 an author-less avoid is not credited to the lord either",
      "lord" not in d_av["doing"] and "Council Hall" in d_av["doing"])

# ===========================================================================
# B. The soul who walks out
# ===========================================================================
print("\n--- B. Nesta leaves ---")
# Stage: the lord in R0 with an attendant of his (a handmaid or page), who
# answers [withdraw, go <place>].
from db.household_generator import page_of   # noqa: E402

def _grown(dob):
    # a grown soul (the cast drops infants, and a child cannot be the attendant)
    try:
        return dob is not None and (_today_d - dob).days >= 16 * 365
    except Exception:
        return False


_today_d = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
A = page_of(conn, pid)
# A fresh world's pages are thin placeholders (written when first spoken to);
# fetch_characters cannot cast a placeholder, so write the attendant (as the
# lazy enrichment lane does) or the turn runs on a bare stand-in sheet.
if A:
    conn.execute("MATCH (c:Character {id: $a}) SET c.is_placeholder = false",
                 {"a": A})
if not A:
    A = next((r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id, c.dob ORDER BY c.id LIMIT 60")
        if r[0] not in (M, N) and _grown(r[1])), None)
if not A:
    raise SystemExit("no soul to play the attendant")
# She must serve the lord for the shadow to be about her (a world copy: free
# to arrange).
conn.execute("MATCH (c:Character {id: $a}) SET c.serves_cid = $p",
             {"a": A, "p": pid})
ve._SERVES_CACHE["t"] = 0.0
check("B0 the attendant is bound to the lord", ve.serves_pairs(conn).get(A)
      == pid)
A_NAME = rows("MATCH (c:Character {id: $a}) RETURN c.name", {"a": A})[0][0]


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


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


def structured(acts=(), speech="Aye, m'lord.", beat="", leave_room=False):
    return {"thought": "t", "acts": list(acts), "speech": speech,
            "beat": beat, "feelings": [], "mood": None, "voice": "normal",
            "leave_room": leave_room, "order": None, "resolve": None,
            "order_response": None, "note_to_self": None,
            "stated_facts": {}, "change_clothing": None}


# The headcount guard (order_engine._role_headcount_guard: no one leaves a post that would stand
# unmanned) is REAL here - it is not stubbed. A fresh world's keep has ONE page, who is then the whole
# office and the guard would refuse her every word; the game would have two. So a second page is
# minted on this copy: a written soul of the keep takes her office (the copy is free to arrange).
_a_roles = rows("MATCH (c:Character {id: $a}) RETURN c.roles", {"a": A})[0][0] or []
_peer = next((r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id")
    if r[0] not in (A, M, N, pid)
    and any(m["id"] == r[0] for m in __import__("db.roster", fromlist=["x"]).fort_roster(
        conn, fort, exclude_player=True))), None)
if _peer and _a_roles:
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": _peer, "r": list(_a_roles)})
check("B0b a second page keeps the office manned (the headcount guard stands, unstubbed)",
      bool(_peer) and not oe._role_headcount_guard(conn, A, 12 * 60))


def stage_b():
    clean_soul(A)
    try:
        ve.end_respite(conn, A)
        oe.clear_self_avoid(conn, A)
    except Exception:
        pass
    end_talk()
    lord_to(R0)
    stand(A, R0)
    lords_talk(A)
    main.parley_stances.clear()
    main.parley_poses.clear()


def cast():
    player, npcs = main.fetch_characters(conn)
    by_id = {n["id"]: n for n in npcs}
    npc_a = by_id.get(A) or {"id": A, "name": A_NAME, "roles": [],
                             "role_desc": "someone"}
    npcs2 = npcs if A in by_id else npcs + [npc_a]
    return player, npcs2, {n["id"]: n for n in npcs2}, [player] + npcs2, npc_a


def a_turn(reply, refuse_schema=False):
    player, npcs, npc_dict, allc, npc_a = cast()
    fake = _Fake(reply, refuse_schema=refuse_schema)
    return parley_turn.resolve_turn(
        main, conn, fake, player, npcs, npc_dict, allc, npc_a,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Is that all?",
        trade_side_effects=False, full_brackets=True, sniff_acts=False,
        tag="probe")


def places_alias():
    player, npcs, npc_dict, allc, npc_a = cast()
    menu = deed_menu.build_deed_menu(
        conn, npc_a, allc, parley_turn._session_for(main, player),
        locations=main.character_locations,
        # The menu the model is SHOWN in the player's parley: main builds it
        # with with_player=True (lane player). Without it the place set - and so
        # the sorted p-aliases - differ from the turn's, and AL[P1] named a
        # different room whenever the player's solar changed the set (fresh
        # interiors have random ids, so it failed on some runs only).
        dests=main._destinations_for(conn, A, with_player=True))
    return menu


stage_b()
menu = places_alias()
AL = menu["alias_of"]
cands = [p["id"] for p in (menu.get("places") or [])
         if p["id"] != R0 and ie._first_step(conn, R0, p["id"]) is not None]
check("B0 the attendant is offered a place she can walk to", bool(cands))
P1 = cands[0]
P1_NAME = next(p.get("label") or p.get("name") or "there"
               for p in menu["places"] if p["id"] == P1)

# --- B1: withdraw + go is a SOLO departure ---------------------------------
print("  [B1] withdraw + go")
stage_b()
now_b = de.now_abs(conn)
# THE VERB FENCE (2026-11-10): `withdraw` is not on the grammar's menu (user
# 10-07), so under json_schema the server drops it as the fence always would
# have; the 10-05 [withdraw, go] habit is read on the json_object FALLBACK,
# which is the lane this turn rides (refuse_schema).
turn1 = a_turn(structured(acts=[{"verb": "withdraw"},
                                {"verb": "go", "target": AL[P1]}],
                          speech="It is all, m'lord. I shall go then."),
               refuse_schema=True)
check("B1 there is NO lead offer for the lord (no chip)",
      not (turn1 or {}).get("lead_request") and not (turn1 or {}).get("goto"))
check("B1 she has left the circle (through the one door)",
      A not in main.active_parley_members)
check("B1 the box is told she left", any(
    e.get("kind") == "left" and e.get("cid") == A
    for e in (turn1 or {}).get("roster_events") or []))
g1 = ie._note(A).get("goto") or {}
check("B1 she is WALKING to the place she named (or already there)",
      g1.get("dest") == P1 or main.character_locations.get(A) == P1)
check("B1 ...she has taken the first step out of the room at once",
      main.character_locations.get(A) != R0)
check("B1 ...no placement by dict-write to the destination unless adjacent "
      "(a real walk)",
      main.character_locations.get(A) == P1
      or ie._hops(conn, main.character_locations.get(A), P1) <
      ie._hops(conn, R0, P1))
check("B1 the lord's talk goes on without her (he is still in it)",
      pid in main.active_parley_members)
so1 = oe.self_order(conn, A, de.now_abs(conn))
check("B1 she has given herself her word for the place (not snapped back "
      "to the rota on arrival)",
      bool(so1) and so1.get("room") == P1)
av1 = oe.self_avoid(conn, A, de.now_abs(conn))
check("B1 withdrawing is AVOIDANCE: a self-avoid of the room she left, "
      "authored by her", bool(av1) and av1.get("room") == R0
      and av1.get("by") == A)
check("B1 ...and, serving the lord, she is on respite from his shadow",
      ve.in_respite(conn, A))
check("B1 the line she spoke is in the turn", "all, m'lord"
      in ((turn1 or {}).get("speech") or ""))

# --- B1b: leave_room + go is the same ---------------------------------------
print("  [B1b] leave_room + go, no withdraw")
stage_b()
turn1b = a_turn(structured(acts=[{"verb": "go", "target": AL[P1]}],
                           speech="I must see to the hall.",
                           leave_room=True))
check("B1b leave_room + go is a solo departure too: no chip",
      not (turn1b or {}).get("lead_request")
      and A not in main.active_parley_members)
check("B1b ...to the place she named",
      (ie._note(A).get("goto") or {}).get("dest") == P1
      or main.character_locations.get(A) == P1)
check("B1b ...own will: respite yes, but NO avoidance (she did not withdraw)",
      ve.in_respite(conn, A)
      and oe.self_avoid(conn, A, de.now_abs(conn)) is None)

# --- B1c: the lord's own command is not a solo departure ---------------------
# (guarded in code by `not npc_order`; asserted structurally so a refactor
#  cannot silently drop it)
import inspect  # noqa: E402
_src = inspect.getsource(parley_turn.resolve_turn)
check("B1c a lord's accepted command (`npc_order`) is outside the solo rule",
      "and not npc_order and not errand_exit and not fetch_prompt" in _src)

# --- B1d: a STRUCTURED bare `go` is her own walk, unless it is an offer --------
print("  [B1d] a bare go")
stage_b()
turn1d = a_turn(structured(acts=[{"verb": "go", "target": AL[P1]}],
                           speech="I will see to it, m'lord."))
check("B1d a structured bare `go` is her own walk: no chip, out of the circle, "
      "walking to the place",
      not (turn1d or {}).get("lead_request")
      and A not in main.active_parley_members
      and ((ie._note(A).get("goto") or {}).get("dest") == P1
           or main.character_locations.get(A) == P1))
check("B1d ...own will, no avoidance (she did not withdraw)",
      oe.self_avoid(conn, A, de.now_abs(conn)) is None
      and ve.in_respite(conn, A))

# ...but with the lord's OUTSTANDING REQUEST for that room she is agreeing to
# take him: the chip, as ever.
stage_b()
main.parley_requested_room = {"id": P1, "name": P1_NAME}
turn1e = a_turn(structured(acts=[{"verb": "go", "target": AL[P1]}],
                           speech="Aye, m'lord. This way."))
main.parley_requested_room = None
check("B1e a bare `go` to the room the lord ASKED for is still the offer "
      "(chip), and she stays",
      bool((turn1e or {}).get("lead_request")) and A in
      main.active_parley_members)

# ...and a sitting of the council: nobody walks out of a formal table on a go.
import parley_session as _ps   # noqa: E402
stage_b()
_ps.set_formal(True, chair_id=A, ev_id="evc_probe", ends_abs=0, seated=(A,),
               room_id=R0)
turn1f = a_turn(structured(acts=[{"verb": "go", "target": AL[P1]}],
                           speech="Shall we adjourn there?"))
_ps.set_formal(False)
# Since the council's 5-step rework (1db21aeb) a formal sitting offers NO
# places at all (deed_menu: `if not _in_council:` around the places), so a
# bare `go` is fenced off as not offered - she stays at the table and no walk
# starts. The law this check guards is unchanged: nobody walks out of it.
check("B1f in a formal sitting a bare `go` takes nobody from the table: "
      "she stays, no walk starts",
      A in main.active_parley_members
      and (ie._note(A).get("goto") or {}).get("dest") != P1
      and main.character_locations.get(A) != P1)

# ...and the BRACKET lane's [go to X] has always meant "shall we walk?".
stage_b()
turn1g = a_turn('{"thought": "", "action": "", "speech": "Shall we? [go to '
                + P1_NAME.replace('"', "") + '] Come.", "stated_facts": {}, '
                '"change_clothing": null, "whisper": false, '
                '"leave_room": false, "order": null}')
check("B1g the bracket lane's [go to X] is still an offer (chip), she stays",
      bool((turn1g or {}).get("lead_request")) and A in
      main.active_parley_members)

check("B1h SOLO_BARE_GO is the one switch for the extension",
      getattr(parley_turn, "SOLO_BARE_GO", None) is True)

# --- B3: an explicit lead is an OFFER; declining it sends her on ------------
print("  [B3] explicit lead")
stage_b()
turn3 = a_turn(structured(acts=[{"verb": "lead", "target": AL[P1]}],
                          speech="Come, I will show you the way.",
                          ))
check("B3 an explicit `lead` act is an offer: chip, and she stays in the talk",
      bool((turn3 or {}).get("lead_request")) and A in
      main.active_parley_members
      and (turn3 or {}).get("goto", {}) and
      (turn3.get("goto") or {}).get("room_id") == P1)
lo = ie._note(A).get("lead_offer") or {}
check("B3 the offer is FILED (she meant to go there)",
      lo.get("dest") == P1 and lo.get("name"))
r3 = main.lead_decline(A)
check("B3 declining it is honoured and she leaves the talk",
      r3.get("declined") is True and A not in main.active_parley_members)
g3 = ie._note(A).get("goto") or {}
check("B3 her own walk to the place she named is INTACT (not dropped)",
      g3.get("dest") == P1 or main.character_locations.get(A) == P1)
so3 = oe.self_order(conn, A, de.now_abs(conn))
check("B3 ...and she has her word for it", bool(so3) and so3.get("room") == P1)

# --- B4: a stale offer is not honoured --------------------------------------
print("  [B4] stale offer")
stage_b()
ie._note(A)["lead_offer"] = {"dest": P1, "dest_name": P1_NAME, "name": A_NAME,
                             "min": de.now_abs(conn)
                             - ie.LEAD_OFFER_FRESH_MIN - 5}
r4 = main.lead_decline(A)
check("B4 a stale offer finds nothing to act on (declined False, still in "
      "the talk, nothing armed)",
      r4.get("declined") is False and A in main.active_parley_members
      and not ie._note(A).get("goto"))

# --- B5: depart_after_parley takes the named place before the rota ----------
print("  [B5] depart_after_parley")
stage_b()
ie._note(A)["lead_offer"] = {"dest": P1, "dest_name": P1_NAME, "name": A_NAME,
                             "min": de.now_abs(conn)}
v5 = ie.depart_after_parley(conn, A, de.now_abs(conn),
                            locations=main.character_locations)
check("B5 a fresh offer is the place she is walked to (not the rota's)",
      v5 == "goto:begin"
      and ((ie._note(A).get("goto") or {}).get("dest") == P1
           or main.character_locations.get(A) == P1))
check("B5 ...and it is consumed", not ie._note(A).get("lead_offer"))
stage_b()
v5b = ie.depart_after_parley(conn, A, de.now_abs(conn),
                             locations=main.character_locations, dest=HALL)
check("B5 an explicit dest still wins as ever",
      v5b in ("goto:begin", "goto:already", "goto:unreachable", None)
      and (v5b != "goto:begin"
           or (ie._note(A).get("goto") or {}).get("dest") == HALL
           or main.character_locations.get(A) == HALL))

# --- B6: the valet shadow honours the respite --------------------------------
print("  [B6] the shadow")
from db.schedule_model import build_castle_pools   # noqa: E402
from db.roster import fort_roster                  # noqa: E402


def shadow(skip=()):
    by_role, chambers = build_castle_pools(conn, fort)
    fort_rooms = set(chambers)
    for key, rs in by_role.items():
        if key != "__fort__":
            fort_rooms.update(rs)
    residents = {r["id"] for r in fort_roster(conn, fort, exclude_player=True)}
    today_ = de.date_of_abs(de.now_abs(conn))
    return ve.shadow_overrides(conn, fort, 12, False,
                               main.character_locations, by_role, fort_rooms,
                               residents, set(skip), day=today_)


def shadow_target(cid, where):
    """Where the shadow would have `cid` stand, starting from `where`:
    the override a resident gets, or the room a visitor is walked into."""
    stand(cid, where)
    out = shadow()
    got = out.get(cid) or (main.character_locations.get(cid)
                           if main.character_locations.get(cid) != where
                           else None)
    stand(cid, where)
    return got


stage_b()
end_talk()
ELSEWHERE = R1 if R1 != R0 else HALL
ve._SERVES_CACHE["t"] = 0.0
conn.execute("MATCH (g:GameState) SET g.valet_state = ''")
check("B6 control: with no respite the shadow stands her at the lord's room",
      shadow_target(A, ELSEWHERE) == R0)
ve.grant_respite(conn, A, de.now_abs(conn))
check("B6 on respite the shadow lets her be",
      shadow_target(A, ELSEWHERE) is None)
check("B6 ...for her alone: a soul who serves nobody gets no respite",
      ve.grant_respite(conn, M, de.now_abs(conn)) is False)
ve.end_respite(conn, A)
check("B6 ended, the shadow resumes", shadow_target(A, ELSEWHERE) == R0)
ve.grant_respite(conn, A, de.now_abs(conn) - ve.RESPITE_MIN - 1)
check("B6 a respite that has run out is no respite",
      not ve.in_respite(conn, A) and shadow_target(A, ELSEWHERE) == R0)
conn.execute("MATCH (g:GameState) SET g.valet_state = ''")
oe.set_self_avoid(conn, A, R0, "the room", 60, de.now_abs(conn))
check("B6 the shadow will not walk her into a room she has barred to herself "
      "(while he stands in it)", shadow_target(A, ELSEWHERE) is None)
oe.clear_self_avoid(conn, A)

# --- B7: the self-avoid and the castle pass ----------------------------------
print("  [B7] the self-avoid and the castle pass")
stage_b()
end_talk()
now7 = de.now_abs(conn)
lord_to(R0)
rec7 = oe.set_self_avoid(conn, A, R0, "the room", 60, now7)
check("B7 a self-avoid is written beside her own slot",
      isinstance(rec7, dict) and rec7.get("by") == A)
_g7, _a7 = oe.orders_for_pass(conn, now7)
check("B7 while the lord stands in that room, the pass keeps her out of it",
      _a7.get(A) == R0)
lord_to(R1 if R1 != R0 else HALL)
_g7b, _a7b = oe.orders_for_pass(conn, now7)
check("B7 once he has walked off the room is hers again (dormant, not "
      "pruned)", A not in _a7b
      and oe.self_avoid(conn, A, now7) is not None)
lord_to(R0)
# The castle pass itself: control first (no protections) then protected.
conn.execute("MATCH (g:GameState) SET g.valet_state = ''")
oe.clear(conn, A)
ve._SERVES_CACHE["t"] = 0.0
elsewhere = R1 if R1 != R0 else HALL
stand(A, elsewhere)
today7 = de.date_of_abs(now7)
tick_engine._castle_pass(fort, 12, today7, main.character_locations, set(),
                         [], random.Random(7))
control_room = main.character_locations.get(A)
check("B7 control: an unprotected attendant is stood at the lord's elbow "
      "by the pass", control_room == R0)
stand(A, elsewhere)
ve.grant_respite(conn, A, now7)
oe.set_self_avoid(conn, A, R0, "the room", 60, now7)
tick_engine._castle_pass(fort, 12, today7, main.character_locations, set(),
                         [], random.Random(7))
check("B7 respite + self-avoid: the pass does NOT put her back in his room",
      main.character_locations.get(A) != R0)
# And without the respite, the avoid alone still bars the room.
stand(A, elsewhere)
ve.end_respite(conn, A)
oe.set_self_avoid(conn, A, R0, "the room", 60, now7)
tick_engine._castle_pass(fort, 12, today7, main.character_locations, set(),
                         [], random.Random(7))
check("B7 the avoid alone also bars the room (the shadow's target is "
      "filtered)", main.character_locations.get(A) != R0)

# The lord's word outranks hers.
oe.clear(conn, A)
oe.give_order(conn, A, "goto", R0, "the room", 30, now7, by_cid=pid)
r7 = oe.set_self_avoid(conn, A, R0, "the room", 60, now7)
check("B7 a live order from the lord refuses the self-avoid (his word "
      "stands)", r7 == "under_orders")
oe.clear(conn, A)

# --- B8: ringing for her, and any order, end both ------------------------------
print("  [B8] ending the respite")
stage_b()
end_talk()
now8 = de.now_abs(conn)
ve.grant_respite(conn, A, now8)
oe.set_self_avoid(conn, A, R0, "the room", 60, now8)
oe.give_order(conn, A, "goto", HALL, "the hall", 30, now8, by_cid=pid)
check("B8 an order from another hand ends her respite",
      not ve.in_respite(conn, A, now8))
check("B8 ...and her own avoidance (the filter would turn her from the very "
      "room he sent her to)", oe.self_avoid(conn, A, now8) is None)
oe.clear(conn, A)
ve.grant_respite(conn, A, now8)
oe.set_self_avoid(conn, A, R0, "the room", 60, now8)
try:
    lord_to(R0)
    stand(A, R0)
    res8 = ve.page_attend()
    check("B8 ringing for her (page_attend) ends the respite",
          not ve.in_respite(conn, A, now8))
    check("B8 ...and her avoidance", oe.self_avoid(conn, A, now8) is None)
except Exception as _pa:
    # page_attend is an HTTP endpoint: it can refuse (page away, asleep).
    print(f"  page_attend refused: {_pa}")
    check("B8 ringing for her (page_attend) answered", False)

# --- B9: prose arms no walk, no tail and no whisper (2026-10-06) ---------------
# The three NPC-prose sniffers REMOVED by the user's decision (deed channel
# contract law 1, "prose never changes the world"): the lead-agreement sniffer
# (a lead offer read out of "I shall lead the way"), the follow-agreement
# sniffer (a tail armed from "I will follow"), and the whisper sniffer (a
# lowered voice read out of a beat). All three ran only on the json_object
# FALLBACK lane, so the negative checks drive that lane with a canned JSON reply
# and no brackets and no acts; each is paired with a POSITIVE control on the
# structured channel that replaced it (`lead` act, `follow` act, `voice` key),
# so a red negative cannot be the harness failing to reach the code.
print("  [B9] prose sniffers removed")


def fallback(speech, action="", whisper="false"):
    return json.dumps({"thought": "", "action": action, "speech": speech,
                       "stated_facts": {}, "change_clothing": None,
                       "whisper": json.loads(whisper), "leave_room": False,
                       "order": None})


# B9a - the lead sniffer. The lord's outstanding request names the room, which
# is exactly what the sniffer needed to arm the chip off her words alone.
stage_b()
main.parley_requested_room = {"id": P1, "name": P1_NAME}
turn9a = a_turn(fallback("Of course, m'lord. I shall lead the way. Follow me, "
                         "this way.",
                         action="turns to lead the way and gestures to follow."))
main.parley_requested_room = None
check("B9a 'I shall lead the way' in her words (and a leading beat) offers NO "
      "walk: no chip, no goto, nothing filed",
      not (turn9a or {}).get("lead_request") and not (turn9a or {}).get("goto")
      and not ie._note(A).get("lead_offer") and not ie._note(A).get("lead"))
stage_b()
main.parley_requested_room = {"id": P1, "name": P1_NAME}
turn9a2 = a_turn(structured(acts=[{"verb": "lead", "target": AL[P1]}],
                            speech="Of course, m'lord. I shall lead the way."))
main.parley_requested_room = None
check("B9a control: the structured `lead` act, same words, IS the offer (chip)",
      bool((turn9a2 or {}).get("lead_request")) and A in
      main.active_parley_members)

# B9b - the follow sniffer.
stage_b()
turn9b = a_turn(fallback("I will follow you, m'lord. I am at your heels, "
                         "I shall keep to your heels.",
                         action="falls in behind him and follows him."))
check("B9b 'I will follow you / at your heels' (and a falls-in-behind beat) "
      "arms NO tail", A not in ie.player_tails())
stage_b()
turn9b2 = a_turn(structured(acts=[{"verb": "follow"}],
                            speech="I will follow you, m'lord."))
check("B9b control: the structured `follow` act, same words, DOES arm the tail",
      A in ie.player_tails())
ie._end_follow(conn, A, de.now_abs(conn), note="probe cleanup")

# B9c - the whisper sniffer (fired only when the turn carried no whisper value
# at all, i.e. `"whisper": null`).
stage_b()
main.is_whispering = False
turn9c = a_turn(fallback("It is nothing, m'lord.",
                         action="lowers her voice to a murmur, speaking under "
                                "her breath.", whisper="null"))
check("B9c a narrated 'lowers her voice / murmurs' lowers nobody's voice",
      main.is_whispering is False)
stage_b()
main.is_whispering = False
_v9 = structured(speech="It is nothing, m'lord.")
_v9["voice"] = "whisper"
turn9c2 = a_turn(_v9)
check("B9c control: the `voice` key set to whisper DOES lower it (sticky)",
      main.is_whispering is True)
main.is_whispering = False

# --- cleanup -------------------------------------------------------------------
end_talk()
for _c in (A, M, N):
    clean_soul(_c)
conn.execute("MATCH (g:GameState) SET g.valet_state = ''")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:\n  " + "\n  ".join(FAILED))
    sys.exit(1)
