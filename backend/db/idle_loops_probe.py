"""
Idle-loops probe — every place the idle engine let a soul decide something
sensible and then silently threw it away, or looped it.

THE LAWS THIS PINS (2026-10-06; the user's rule: "NPCs should feel like real
role-playing players who are also in the game. They need to be able to see and
do things to achieve their goals.")
------------------------------------------------------------------------------
  P1  A far per-fort LANDMARK (great hall, chapel, gate passage, courtyard) is
      not OFFERED in a soul's reach, but a resolve that NAMES one is accepted
      (it was refused ~25 times in the logs). _reach_split carries the names.
  P2  A place phrase is read the way a person means it: "by the armoury",
      "in the great hall", a name with or without its "the"; her DUTY role,
      when no room bears its name, is where the duty is done (or "here").
      No fuzzy matching: a typo is still refused.
  P3  Naming the room she already stands in is "here" (the stay-put path).
  P4  The log tells a REJECTED resolve (`resolve rejected`) from an absent
      one (`no resolve`). (The minutes she gave no longer stretch the turn:
      `again_min` is gone, a model's is not read, and what holds her is the act's
      row in idle_engine.OCCUPY_MIN - occupy_probe.)
  P5  `spent_today` is told on EVERY turn of that game day, in the one fixed
      line, and cleared when the day changes.
  P6  seek_company: arriving among awake people fills the bar a little and
      settles her 30-60 game minutes (company_min, per soul and day); arriving at
      an empty room she may seek again but not back to the room she just left
      for an hour.
  P7  Intent spelling: case, spaces, hyphens, "passetime".
  P8  A soul may knock at the lord's door on a formal grudge, a poor opinion
      of him, or ill will without fear — and otherwise broods, with a reason
      logged. P9: a begin_scheme aimed at him is the same knock.
  P10 A soul held on a SICKBED sends for the physician: he walks to her room
      and treats her on arrival; she is not offered him while he comes.
  P11 A goto is PAUSED (not ended) while its owner is mid-talk, except the
      scene's own walk and a walk begun this very moment.
  P12 An infant searcher no longer raises UnboundLocalError.
  P13 A resolve the feet cannot honour is withheld, not left orphaned.
  P14 A barred eat/rest walk meets the want where she stands, or backs the
      forced lane off her; the lane never ends the pump on her account.
  P15 advance_plot stages the next UNSTAGED beat.
  P16 A resolve to the room her intent has ALREADY sent her to (eat -> the
      hall, and "I will be in the hall") no longer replaces that walk with a
      purposeless one: she arrives and EATS (Nesta Potter ate nothing three
      turns running in the 2026-10-06 live run).

The LLM is stubbed throughout. Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe idle_loops_probe
"""
import contextlib
import io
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
from db import drama_engine as de          # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import order_engine as oe          # noqa: E402
from db import physician_engine as pe      # noqa: E402
from db import temp_traits_engine as tte   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def captured(fn, *a, **kw):
    """(result, stdout text) of a call."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    return res, buf.getvalue()


conn = main.conn

# --- The stage ----------------------------------------------------------------
conn.execute("MATCH (g:GameState) SET g.current_time = 660")   # 11:00, awake
NOW = de.now_abs(conn)
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
from db.household_generator import role_key_of  # noqa: E402
_all = [(r[0], r[1], r[2]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL RETURN c.id, c.name, c.roles ORDER BY c.id "
    "LIMIT 120")]
# S holds NO office (the headcount guard would refuse an office-holder's word
# as last_at_the_post); the rest are whoever comes.
_free = [(c, n) for c, n, r in _all if not role_key_of(list(r or []))]
assert _free and len(_all) >= 6, "the world needs a soul with no office"
S, S_n = _free[0]
from db import order_engine as _oe_stage  # noqa: E402
# A newer world's first souls by id can already carry a standing order (a ruler
# "seeing the day's duties through"), which vetoes the forced-needs lane for them
# by design (P14f needs O forced); the cast is souls with none.
souls = [(c, n) for c, n, _r in _all if c != S
         and not _oe_stage.active_order(conn, c, NOW + 11)]
(O, O_n), (D, D_n), (H, H_n), (X, X_n), (Y, Y_n) = souls[:5]
print(f"S {S_n}; O {O_n}; physician {D_n}; H {H_n}; X {X_n}; Y {Y_n}")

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
room_ids = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "RETURN r.id ORDER BY r.id", {"s": keep_id})]
ROOM2 = next((r for r in room_ids if r != ROOM
              and ie._first_step(conn, ROOM, r) is not None), None)
ROOM3 = next((r for r in room_ids if r not in (ROOM, ROOM2)
              and ie._first_step(conn, ROOM, r) is not None), None)
check("stage: three joined rooms in the keep",
      bool(ROOM) and bool(ROOM2) and bool(ROOM3), f"{ROOM} {ROOM2} {ROOM3}")


def room_name(rid):
    r = rows("MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": rid})
    return r[0][0] if r else None


def member(cid, name, role_key=None, age=30):
    return {"cid": cid, "name": name, "role_key": role_key, "rank": "low",
            "gender": "", "traits": set(), "is_placeholder": False,
            "age": age, "roles": []}


mS, mO = member(S, S_n), member(O, O_n)
mD = member(D, D_n, role_key="physician")
mH, mX, mY = member(H, H_n), member(X, X_n), member(Y, Y_n)
ROSTER = [mS, mO, mD, mH, mX, mY]

ASLEEP, PARLEY, RIDERS, HELD = set(), set(), set(), {}
ie._is_asleep = lambda m, hour, day_key: m["cid"] in ASLEEP
ie._parley_members = lambda: set(PARLEY)
ie._journey_riders = lambda: set(RIDERS)
ie._roster_hint = lambda conn_, fort_: ROSTER
de.live_overrides = lambda conn_, fort_: dict(HELD)
TREATS = []
_real_treat = pe.treat_patient


def _fake_treat(conn_, phys, patient, cond, now_min):
    TREATS.append((phys, patient, cond))
    return {"success": True, "roll": 99, "dc": 50, "message": "probe"}


pe.treat_patient = _fake_treat
FILLS = []
_real_fill = ie._needs_fill


def _rec_fill(conn_, cid, now_min, why="", **deltas):
    FILLS.append((cid, why, dict(deltas)))
    return None


ie._needs_fill = _rec_fill

L = {S: ROOM, O: ROOM, D: ROOM, H: ROOM, X: ROOM, Y: ROOM, pid: ROOM}
# _destinations_for and _first_step read the LIVE map: put the cast where the
# probe says they are.
for _c in (S, O, D, H, X, Y):
    main.character_locations[_c] = ROOM


def snap(m, locs=None):
    return ie._snapshot_context(conn, fort_id, m, ROSTER, locs or L, pid, NOW)


def reset_notes():
    ie._notes.clear()
    ie._decision_log.clear()


# --- the fake model -----------------------------------------------------------
class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = None


class _Resp:
    def __init__(self, content):
        self.choices = [type("C", (), {"message": _Msg(content)})()]


class _FakeClient:
    def __init__(self, reply):
        outer = self
        self.reply = reply

        class _Comp:
            def create(self, **kw):
                return _Resp(json.dumps(outer.reply))

        self.chat = type("Chat", (), {"completions": _Comp()})()


def decide(reply, ctx):
    return captured(ie._decide_llm, _FakeClient(reply),
                    dict(ctx, letter=None))


# ===========================================================================
print("\n--- P1: a far landmark may be NAMED, though it is not offered ---")
# ===========================================================================
CTX = {"cid": S, "name": S_n, "reach": ["Kitchen", "Long Gallery"],
       "reach_far": ["Great Hall", "Chapel"], "room_name": "Solar",
       "room": ROOM}
r = ie._parse_resolve(CTX, {"place": "the Great Hall", "minutes": 60})
check("P1a a far landmark named in a resolve is accepted",
      r and r["place"] == "Great Hall" and not r["here"], str(r))
check("P1b ...in any case or spelling of the article",
      all((ie._parse_resolve(CTX, {"place": p, "minutes": 60}) or {})
          .get("place") == "Great Hall"
          for p in ("Great Hall", "the great hall", "The Great Hall")))
check("P1c ...the chapel too", (ie._parse_resolve(
    CTX, {"place": "Chapel", "minutes": 60}) or {}).get("place") == "Chapel")
check("P1d a landmark the fort does not have is still refused",
      ie._parse_resolve(CTX, {"place": "the Dragon Vault",
                              "minutes": 60}) is None)
check("P1e without reach_far a landmark is refused (as before)",
      ie._parse_resolve(dict(CTX, reach_far=[]), {"place": "Great Hall",
                                                  "minutes": 60}) is None)
# ...and against the real castle: any soul with a flagged far landmark.
found = None
for cid_, room_ in list(main.character_locations.items())[:120]:
    if not room_ or cid_ == pid:
        continue
    try:
        dests = main._destinations_for(conn, cid_)
    except Exception:
        continue
    if any(d.get("landmark") for d in dests):
        found = cid_
        break
if found:
    near, far = ie._reach_split(conn, found)
    check("P1f real castle: the far landmarks come back as `far`, not in the "
          "offered reach", bool(far) and not (set(far) & set(near or [])),
          f"{far} {near}")
    rctx = {"cid": found, "name": "X", "reach": near or [], "reach_far": far,
            "room_name": "", "room": None}
    got = ie._parse_resolve(rctx, {"place": "the " + far[0], "minutes": 60})
    check("P1g real castle: naming a far landmark is accepted",
          bool(got) and got["place"] == far[0], str(got))
    rid, rnm = ie._resolve_place_named(conn, found, far[0])
    check("P1h ...and the server resolves it to a room it can walk to",
          rid is not None and rnm == far[0], f"{rid} {rnm}")
else:
    print("  (note: no far landmark in this castle — P1f-h are vacuous here)")
check("P1i a held soul is offered nowhere and may name nothing far",
      ie._reach_split(conn, S, {S: ROOM}) == (None, []))

# ===========================================================================
print("\n--- P2: place phrases are read the way a person means them ---")
# ===========================================================================
C2 = {"cid": S, "name": S_n,
      "reach": ["Armoury", "Kennels", "The Long Gallery", "Kitchen Garden",
                "Great Hall Passage", "Great Hall"],
      "reach_far": [], "room_name": "Solar", "room": ROOM,
      "duty_role": None, "duty_room": None}


def place(p, ctx=C2):
    return (ie._parse_resolve(ctx, {"place": p, "minutes": 60}) or {})


check("P2a \"by the armoury\" is the Armoury",
      place("by the armoury").get("place") == "Armoury")
check("P2b \"at the Kennels.\" is the Kennels (case, full stop)",
      place("at the Kennels.").get("place") == "Kennels")
check("P2c \"into the great hall\" is the Great Hall — EXACT before containment "
      "(\"Great Hall Passage\" also contains it)",
      place("into the great hall").get("place") == "Great Hall")
check("P2d \"long gallery\" matches \"The Long Gallery\" (leading the)",
      place("long gallery").get("place") == "The Long Gallery")
check("P2e \"in the Long Gallery\" matches it too",
      place("in the Long Gallery").get("place") == "The Long Gallery")
check("P2f toward / towards / near / beside are stripped",
      all(place(f"{w} the kennels").get("place") == "Kennels"
          for w in ("toward", "towards", "near", "beside", "to")))
check("P2g NO fuzzy matching: a typo is refused",
      ie._parse_resolve(C2, {"place": "the armory", "minutes": 60}) is None)
check("P2h an empty phrase after stripping is refused",
      ie._parse_resolve(C2, {"place": "by the", "minutes": 60}) is None)
check("P2i \"in here\" / \"here\" are the stay-put path",
      place("in here").get("here") is True and place("here").get("here"))
# her duty role, when no room bears its name
C2d = dict(C2, duty_role="forge", duty_room=("room_forge", "Smithy"))
got = place("by the forge", C2d)
check("P2j her duty role resolves to where the duty is done",
      got.get("place") == "Smithy" and got.get("room_id") == "room_forge"
      and got.get("here") is False, str(got))
check("P2k ...but a real room of that name wins over the duty role",
      place("by the kennels", dict(C2d, duty_role="kennels")).get("place")
      == "Kennels")
check("P2l ...and standing in her duty room is simply \"here\"",
      place("by the forge", dict(C2d, room="room_forge")).get("here") is True)
check("P2m ...with the duty room unknown it is \"here\", not a refusal",
      place("by the forge", dict(C2d, duty_room=None)).get("here") is True)
check("P2n a role she does NOT hold is still refused",
      ie._parse_resolve(C2d, {"place": "by the stables",
                              "minutes": 60}) is None)
# the duty line the model copies
mDuty = member(D, D_n, role_key="physician")
act, role_words = ie._duty_parts(mDuty, 11, "2026-01-01")
line = ie._duty_now(mDuty, 11, "2026-01-01")
check("P2o _duty_now is unchanged in shape (act[, by the role])",
      (line is None and act is None)
      or (line == (f"{act}, by the {role_words}" if role_words else act)),
      f"{line} / {act} / {role_words}")
SNAP_S = snap(mS)
check("P2p the snapshot carries reach_far, duty_role and duty_room keys",
      all(k in SNAP_S for k in ("reach_far", "duty_role", "duty_room")))
# _resolve_place_named: lenient too, exact first
_dn = main._destinations_for(conn, S)
if _dn:
    nm = _dn[0]["name"]
    rid, rnm = ie._resolve_place_named(conn, S, "by the " + nm.lower())
    check("P2q _resolve_place_named takes the same leniency",
          rid == _dn[0]["id"] or rnm == nm, f"{rid} {rnm} vs {_dn[0]}")

# ===========================================================================
print("\n--- P3: naming the room she is in is staying put ---")
# ===========================================================================
C3 = {"cid": S, "name": S_n, "reach": ["Larder", "Kitchen Garden"],
      "reach_far": ["Great Hall"], "room_name": "Kitchen", "room": ROOM}
check("P3a her own room named is \"here\"",
      place("the kitchen", C3).get("here") is True)
check("P3b ...EXACT beats a longer name that merely contains it "
      "(\"Kitchen Garden\")", place("Kitchen", C3).get("here") is True)
check("P3c ...in any phrasing", place("at the Kitchen.", C3).get("here"))
check("P3d another room is still another room",
      place("the larder", C3).get("place") == "Larder")
check("P3e a far landmark she stands in is \"here\" too (not walked to)",
      place("great hall", dict(C3, room_name="Great Hall")).get("here")
      is True)
check("P3f a PARTIAL name of her own room is not a stay-put (\"hall\" is "
      "inside \"great hall\", a room she has not named)",
      ie._parse_resolve(dict(C3, reach_far=[], room_name="Hall"),
                        {"place": "the great hall", "minutes": 60}) is None)

# ===========================================================================
print("\n--- P4: the log tells a rejected resolve from an absent one; "
      "neither carries an again_min ---")
# ===========================================================================
reset_notes()
d, out = decide({"intent": "brood", "target": None, "again_min": 10,
                 "resolve": {"place": "The Dragon Vault", "minutes": 120,
                             "because": "x"}}, SNAP_S)
check("P4a a rejected resolve leaves the decision without a resolve",
      d["resolve"] is None)
check("P4b ...and the minutes she gave no longer stretch the turn: the "
      "decision carries no again_min at all (the model's, 10, is not read)",
      "again_min" not in d, str(sorted(d)))
check("P4c ...and the log says `resolve rejected`, not `no resolve`",
      "resolve rejected" in out and "no resolve in" not in out, out[-300:])
d, out = decide({"intent": "brood", "target": None, "again_min": 10,
                 "resolve": None}, SNAP_S)
check("P4d explicit resolve: null stays quiet (no log spam, no again_min)",
      "no resolve in" not in out and "resolve rejected" not in out
      and "again_min" not in d, f"{sorted(d)} {out[-200:]}")
d_miss, out_miss = decide({"intent": "brood", "target": None, "again_min": 10}, SNAP_S)
check("P4d2 omitted resolve key logs `no resolve in`, still no again_min",
      "no resolve in" in out_miss and "resolve rejected" not in out_miss
      and "again_min" not in d_miss, f"{sorted(d_miss)} {out_miss[-200:]}")
d, out = decide({"intent": "brood", "target": None, "again_min": 10,
                 "resolve": {"place": "The Dragon Vault"}}, SNAP_S)
check("P4e a rejected resolve with NO minutes carries no again_min either",
      d["resolve"] is None and "again_min" not in d, str(sorted(d)))
d, out = decide({"intent": "brood", "target": None, "again_min": 10,
                 "resolve": {"place": "The Dragon Vault", "minutes": 9999}},
                SNAP_S)
check("P4f ...nor does a huge one (nothing is clamped: nothing is read)",
      d["resolve"] is None and "again_min" not in d, str(sorted(d)))

# ===========================================================================
print("\n--- P5: spent_today is said on every turn of the day ---")
# ===========================================================================
EXACT = ("your hours of your own are spent for today: until tomorrow your "
         "duty and the words others give you decide where you are, so leave "
         "'resolve' null")
check("P5a the standing line is the user's wording, verbatim",
      ie._SPENT_TODAY_LINE == EXACT)
check("P5b _REFUSAL_WORDS is untouched",
      ie._REFUSAL_WORDS["spent_today"]
      == "you have already had your hours of your own today"
      and len(ie._REFUSAL_WORDS) == 6)
reset_notes()
ie._note(S)["resolve_refused"] = "spent_today"
l1 = ie._refused_line_for(S, ie._notes[S], NOW)
l2 = ie._refused_line_for(S, ie._notes[S], NOW + 5)
l3 = ie._refused_line_for(S, ie._notes[S], NOW + 600)
check("P5c the refusal turn and every later turn that day say the line",
      l1 == l2 == l3 == EXACT, f"{l1!r} {l2!r}")
check("P5d the next game day clears it",
      ie._refused_line_for(S, ie._notes[S], NOW + 1440) is None
      and "resolve_spent_day" not in ie._notes[S])
ie._note(S)["resolve_refused"] = "asleep"
check("P5e any other refusal is still said once, in its own words",
      (ie._refused_line_for(S, ie._notes[S], NOW) or "").endswith(
          "you were asleep")
      and ie._refused_line_for(S, ie._notes[S], NOW) is None)
# end to end: the real ledger refuses, the next snapshots all carry the line
reset_notes()
oe.clear_self(conn, S)
res = None
for _ in range(40):
    res = oe.set_self_order(conn, S, ROOM, room_name(ROOM) or "here", 480,
                            NOW, origin="decided")
    if not isinstance(res, dict):
        break
check("P5f the real ledger refuses with spent_today once the day's hours "
      "are used", res == "spent_today", str(res))
d_here = {"intent": "brood", "target": None, "doing": "x", "again_min": None,
          "resolve": {"place": None, "here": True, "minutes": 60,
                      "because": "again"}}
_a, _o = captured(ie._execute, conn, fort_id, snap(mS), dict(d_here), dict(L),
                  pid, [])
check("P5g _execute notes the refusal",
      ie._notes.get(S, {}).get("resolve_refused") == "spent_today",
      str(ie._notes.get(S)))
s1 = snap(mS).get("refused_line")
s2 = snap(mS).get("refused_line")
s3 = snap(mS).get("refused_line")
check("P5h three snapshots in a row all carry the standing line",
      s1 == s2 == s3 == EXACT, f"{s1!r} {s2!r} {s3!r}")
oe.clear_self(conn, S)

# ===========================================================================
print("\n--- P6: seek_company — arriving counts; the ping-pong ends ---")
# ===========================================================================
tick = ie._pulse_tick["n"]


def company_goto(cid, dest, origin, dest_name="Great Hall"):
    ie._notes.setdefault(cid, {})["goto"] = {
        "dest": dest, "dest_name": dest_name, "name": "x", "stalls": 0,
        "started_min": NOW, "last_step_min": NOW - 1,
        "last_step_tick": tick - 1, "started_tick": tick,
        "purpose": "company", "origin": origin}


reset_notes()
FILLS.clear()
ASLEEP.clear()
L6 = {S: ROOM2, O: ROOM2, D: ROOM3, H: ROOM3, X: ROOM3, Y: ROOM3, pid: ROOM3}
company_goto(S, ROOM2, ROOM)
ie._advance_gotos(conn, fort_id, L6, ROSTER, pid, [], NOW + 1)
n6 = ie._notes.get(S, {})
check("P6a arriving among an awake soul fills the company bar a little",
      any(c == S and k.get("social") == ie.COMPANY_ARRIVAL_SOCIAL
          for c, _w, k in FILLS), str(FILLS))
check("P6b ...and she is not offered a turn for 30-60 game minutes "
      "(company_min: deterministic per soul and day)",
      30 <= ie.company_min(S, de.date_of_abs(NOW + 1).isoformat()) <= 60
      and n6.get("next_after", 0) == NOW + 1 + ie.company_min(
          S, de.date_of_abs(NOW + 1).isoformat())
      and n6.get("urge", 0) < 4, str(n6))
check("P6c ...the walk is over", not n6.get("goto"))
# the other soul asleep: the room is empty of company
reset_notes()
FILLS.clear()
ASLEEP.add(O)
company_goto(S, ROOM2, ROOM)
ie._advance_gotos(conn, fort_id, L6, ROSTER, pid, [], NOW + 1)
n6 = ie._notes.get(S, {})
check("P6d a sleeper is not company: nothing filled, back to the league",
      not any(c == S for c, _w, _k in FILLS) and n6.get("urge", 0) >= 4
      and n6.get("next_after") == NOW + 1, f"{FILLS} {n6}")
check("P6e ...and the room she came from is struck off for an hour",
      (n6.get("company_avoid") or {}).get("room") == ROOM
      and n6["company_avoid"]["until"] == NOW + 1 + ie.COMPANY_AVOID_ORIGIN_MIN,
      str(n6.get("company_avoid")))
ASLEEP.clear()
# the player alone in the room is company
reset_notes()
FILLS.clear()
L6p = {S: ROOM2, O: ROOM3, D: ROOM3, H: ROOM3, X: ROOM3, Y: ROOM3, pid: ROOM2}
company_goto(S, ROOM2, ROOM)
ie._advance_gotos(conn, fort_id, L6p, ROSTER, pid, [], NOW + 1)
check("P6f the lord alone in the room is company",
      any(c == S for c, _w, _k in FILLS), str(FILLS))
# _company_room: exclude the origin within 60 min
fort_rooms = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
    "-[:CONTAINS]->(rm:LocationNode) WHERE b.type = 'Structure' "
    "AND rm.type = 'Room' RETURN rm.id, rm.name ORDER BY rm.name, rm.id",
    {"f": fort_id})
cands = [(rid, nm) for rid, nm in fort_rooms
         if any(k in str(nm).lower() for k in ie._COMPANY_ROOM_WORDS)]
if len(cands) >= 2:
    (R1, R1n), (R2, R2n) = cands[0], cands[1]
    start = next((r for r in room_ids if r not in (R1, R2)), ROOM)
    LC = {S: start, O: R1, D: R1, H: R1, X: R2, pid: start}
    ie._notes.clear()
    first = ie._company_room(conn, fort_id, S, LC, NOW)
    ie._notes[S] = {"company_avoid": {"room": first[0] if first else R1,
                                      "until": NOW + 60}}
    avoided = first[0] if first else R1
    second = ie._company_room(conn, fort_id, S, LC, NOW)
    check("P6g the busiest room is chosen when nothing is struck off",
          first is not None, str(first))
    check("P6h ...and the struck-off room is not chosen again within the hour",
          second is None or second[0] != avoided, f"{first} -> {second}")
    third = ie._company_room(conn, fort_id, S, LC, NOW + 61)
    check("P6i ...after the hour it is fair game again",
          third is not None and third[0] == first[0], f"{first} {third}")
    check("P6j (without now_min the old behaviour stands)",
          ie._company_room(conn, fort_id, S, LC)[0] == first[0])
else:
    print("  (note: fewer than two company rooms in this castle — P6g-j "
          "skipped)")

# ===========================================================================
print("\n--- P7: intent spelling ---")
# ===========================================================================
check("P7a case: \"Work\" / \"EAT\" / \"Brood\"",
      [ie.normalize_intent(x) for x in ("Work", "EAT", "Brood")]
      == ["work", "eat", "brood"])
check("P7b spaces and hyphens fold to underscores",
      [ie.normalize_intent(x) for x in ("Seek Company", " seek-person ",
                                        "SEEK  PHYSICIAN")]
      == ["seek_company", "seek_person", "seek_physician"])
check("P7c \"passetime\" and \"pass time\" are pastime",
      [ie.normalize_intent(x) for x in ("passetime", "Passetime",
                                        "pass time")] == ["pastime"] * 3)
check("P7d aliases still work after the fold",
      ie.normalize_intent("Dine") == "eat"
      and ie.normalize_intent("Confront-Player") == "confront_person")
check("P7e None and rubbish stay harmless",
      ie.normalize_intent(None) == "" and ie.normalize_intent("  ") == ""
      and ie.normalize_intent("Fly Away") == "fly_away")
d, out = decide({"intent": "Seek Company", "target": None, "again_min": 30,
                 "resolve": None}, SNAP_S)
check("P7f a capitalised intent in a real decision is not demoted",
      d["intent"] == "seek_company" and "brood by demotion" not in out,
      f"{d['intent']} {out[-200:]}")

# ===========================================================================
print("\n--- P8/P9: the knock at the lord's door ---")
# ===========================================================================
check("P8a the formal grudge is a basis",
      ie._lord_confront_basis({"player_grudge": True}) is not None)
check("P8b opinion <= -10 is a basis",
      ie._lord_confront_basis({"opinion_of_player": -10,
                               "fear_of_player": 90}) is not None)
check("P8c a mild dislike with little fear is a basis (the dare)",
      ie._lord_confront_basis({"opinion_of_player": -3,
                               "fear_of_player": 20}) is not None)
check("P8d ...a mild dislike with real fear is not",
      ie._lord_confront_basis({"opinion_of_player": -3,
                               "fear_of_player": 60}) is None)
check("P8e ...an unafraid soul with no ill will is not",
      ie._lord_confront_basis({"opinion_of_player": 0,
                               "fear_of_player": 0}) is None
      and ie._lord_confront_basis({"opinion_of_player": 40,
                                   "fear_of_player": 0}) is None)
SEARCHES = []
_real_search = ie._begin_search


def _fake_search(conn_, fort_, cid, name, target, decision, locations, roster,
                 player_id, events_out, now_min, hostile=False, tone=None,
                 **_kw):
    SEARCHES.append({"cid": cid, "target": target, "hostile": hostile})
    return "seek:begin"


ie._begin_search = _fake_search
LORD = {"is_player": True, "name": pname}


def confront(intent, ctx_over, held=False, locs=None):
    SEARCHES.clear()
    HELD.clear()
    if held:
        HELD[S] = ROOM
    ctx = dict(snap(mS), arc=None, **ctx_over)
    dec = {"intent": intent, "target": dict(LORD), "doing": "x",
           "reasoning": "a wrong to settle", "again_min": None}
    applied, out = captured(ie._execute, conn, fort_id, ctx, dec,
                            dict(locs or L), pid, [])
    HELD.clear()
    return applied, out


applied, out = confront("confront_person", {"player_grudge": True,
                                            "opinion_of_player": 0,
                                            "fear_of_player": 0})
check("P8f the formal grudge: the knock (hostile hunt for the lord)",
      applied == "seek:begin" and SEARCHES
      and SEARCHES[0]["hostile"] and SEARCHES[0]["target"].get("is_player"),
      f"{applied} {SEARCHES}")
applied, out = confront("confront_person", {"player_grudge": False,
                                            "opinion_of_player": -15,
                                            "fear_of_player": 80})
check("P8g NO formal grudge, opinion -15: the same knock",
      applied == "seek:begin" and SEARCHES and SEARCHES[0]["hostile"],
      f"{applied} {SEARCHES}")
applied, out = confront("confront_person", {"player_grudge": False,
                                            "opinion_of_player": -4,
                                            "fear_of_player": 10})
check("P8h opinion -4 and little fear: the dare, the same knock",
      applied == "seek:begin" and SEARCHES, f"{applied} {SEARCHES}")
applied, out = confront("confront_person", {"player_grudge": False,
                                            "opinion_of_player": 5,
                                            "fear_of_player": 5})
check("P8i no grudge, no ill will: brood, and the log says why",
      applied == "brood" and not SEARCHES
      and "no formal grudge" in out and "brood" in out, f"{applied} {out}")
applied, out = confront("confront_person", {"player_grudge": False,
                                            "opinion_of_player": -50,
                                            "fear_of_player": 5}, held=True)
check("P8j a HELD soul (gaol, sickbed, a scene) broods whatever she feels",
      applied == "brood" and not SEARCHES, f"{applied} {SEARCHES}")
applied, out = confront("confront_person", {"player_grudge": False,
                                            "opinion_of_player": -50,
                                            "fear_of_player": 5})
# confronting a MORTAL is unchanged: never gated by the lord's rule
SEARCHES.clear()
ctx_m = dict(snap(mS), arc=None, player_grudge=False, opinion_of_player=50,
             fear_of_player=50)
_a, _o = captured(ie._execute, conn, fort_id, ctx_m,
                  {"intent": "confront_person",
                   "target": {"cid": O, "name": O_n}, "doing": "x",
                   "reasoning": "a wrong", "again_min": None}, dict(L), pid,
                  [])
check("P8k confronting a MORTAL is not gated by the lord rule",
      _a == "seek:begin" and SEARCHES and SEARCHES[0]["target"].get("cid") == O,
      f"{_a} {SEARCHES}")
# P9
applied, out = confront("begin_scheme", {"player_grudge": False,
                                         "opinion_of_player": -20,
                                         "fear_of_player": 20,
                                         "grudge": None})
check("P9a a scheme against the lord, ill will: the same knock at his door",
      applied == "seek:begin" and SEARCHES and SEARCHES[0]["hostile"]
      and SEARCHES[0]["target"].get("is_player"), f"{applied} {SEARCHES}")
applied, out = confront("begin_scheme", {"player_grudge": False,
                                         "opinion_of_player": 30,
                                         "fear_of_player": 0,
                                         "grudge": None})
check("P9b ...without cause she broods, as before",
      applied == "brood" and not SEARCHES, f"{applied} {SEARCHES}")
applied, out = confront("begin_scheme", {"player_grudge": False,
                                         "opinion_of_player": -20,
                                         "fear_of_player": 0,
                                         "grudge": None}, held=True)
check("P9c a held soul's scheme against the lord broods",
      applied == "brood" and not SEARCHES, f"{applied} {SEARCHES}")
ie._begin_search = _real_search

# ===========================================================================
print("\n--- P10: the bedridden soul sends for the physician ---")
# ===========================================================================
reset_notes()
ie._PHYSICIAN_TREATED.clear()
for _c in (S, D):
    for t in ("Wounded", "Ill", "Feverish", "Convalescing"):
        tte.remove_temp_trait(conn, _c, t)
tte.add_temp_trait(conn, S, "Ill", 3 * 1440, NOW, source="probe")
sick_detail = {"sick": {"cid": S, "room": ROOM, "until": NOW + 5 * 1440}}
gaol_detail = {"gaol": {"cid": X, "room": ROOM, "until": NOW + 3 * 1440}}
day_now = de.date_of_abs(NOW)


def make_event(ev_id, detail, subj):
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr, type: 'life_event',
            fort_id: $fort, room_id: $room, room_name: '', subject_id: $subj,
            target_id: '', thread_id: '', template_key: 'took_ill',
            state: 'occurred', juiciness: 3, is_public: true,
            abs_minute: $abs, duration_min: 60, created_date: $day,
            rumor_t0: 0, detail: $detail})
        """,
        {"id": ev_id, "descr": "probe", "fort": fort_id, "room": ROOM,
         "subj": subj, "abs": NOW, "day": day_now,
         "detail": json.dumps(detail)})


make_event("evp_sick_S", sick_detail, S)
make_event("evp_gaol_X", gaol_detail, X)
make_event("evp_both_Y", {"sick": {"cid": Y, "room": ROOM,
                                   "until": NOW + 1440},
                          "gaol": {"cid": Y, "room": ROOM,
                                   "until": NOW + 1440}}, Y)
check("P10a a live sick record is a SICKBED",
      ie._held_by_sickbed(conn, fort_id, S, NOW) is True)
check("P10b a gaol record is not", ie._held_by_sickbed(
    conn, fort_id, X, NOW) is False)
check("P10c sick AND gaoled is the gaol", ie._held_by_sickbed(
    conn, fort_id, Y, NOW) is False)
check("P10d a hale soul is no sickbed", ie._held_by_sickbed(
    conn, fort_id, H, NOW) is False)
check("P10e an expired record is no sickbed", ie._held_by_sickbed(
    conn, fort_id, S, NOW + 6 * 1440) is False)

L10 = {S: ROOM, D: ROOM2, O: ROOM, H: ROOM, pid: ROOM}
HELD.clear()
HELD[S] = ROOM
SNAP10 = ie._snapshot_context(conn, fort_id, mS, ROSTER, L10, pid, NOW)
check("P10f the sick, held soul is offered the physician (data)",
      (SNAP10.get("physician") or {}).get("cid") == D
      and SNAP10.get("held") is True, str(SNAP10.get("physician")))
TREATS.clear()
ASLEEP.add(D)
a10, o10 = captured(ie._execute, conn, fort_id, SNAP10,
                    {"intent": "seek_physician", "target": None,
                     "doing": None, "again_min": None}, dict(L10), pid, [])
check("P10g the physician ASLEEP: brood, with a log line, nobody walks",
      a10 == "brood" and "asleep" in o10 and "not now" in o10
      and not (ie._notes.get(D) or {}).get("goto"), f"{a10} {o10}")
ASLEEP.clear()
# a gaoled soul is not helped
HELD.clear()
HELD[X] = ROOM
tte.add_temp_trait(conn, X, "Ill", 3 * 1440, NOW, source="probe")
SNAPX = ie._snapshot_context(conn, fort_id, mX, ROSTER,
                             {X: ROOM, D: ROOM2, pid: ROOM}, pid, NOW)
a10x, _o = captured(ie._execute, conn, fort_id, SNAPX,
                    {"intent": "seek_physician", "target": None,
                     "doing": None, "again_min": None},
                    {X: ROOM, D: ROOM2, pid: ROOM}, pid, [])
check("P10h a GAOLED soul cannot send for him: brood, nobody walks",
      a10x == "brood" and not (ie._notes.get(D) or {}).get("goto"),
      f"{a10x} {ie._notes.get(D)}")
tte.remove_temp_trait(conn, X, "Ill")
# the sickbed's call
HELD.clear()
HELD[S] = ROOM
ie._notes.pop(D, None)
ie._decision_log.clear()
L10c = dict(L10)
a10c, o10c = captured(ie._execute, conn, fort_id, SNAP10,
                      {"intent": "seek_physician", "target": None,
                       "doing": None, "again_min": None}, L10c, pid, [])
G10 = (ie._notes.get(D) or {}).get("goto") or {}
check("P10i she SENDS FOR him: the physician walks to HER room",
      a10c == "seek_physician:sent_for" and G10.get("purpose")
      == "physician_call" and G10.get("dest") == ROOM
      and G10.get("patient") == S and not (ie._notes.get(S) or {}).get("goto"),
      f"{a10c} {G10}")
check("P10j ...a narration line lands in the idle log",
      any(e.get("doing") == f"{S_n} sends for {D_n}"
          for e in ie._decision_log), str(list(ie._decision_log)[-3:]))
SNAP10b = ie._snapshot_context(conn, fort_id, mS, ROSTER, L10c, pid, NOW)
check("P10k while he comes she is NOT offered the physician again",
      SNAP10b.get("physician") is None, str(SNAP10b.get("physician")))
a10d, o10d = captured(ie._execute, conn, fort_id, SNAP10,
                      {"intent": "seek_physician", "target": None,
                       "doing": None, "again_min": None}, L10c, pid, [])
check("P10l ...and a nudge at the same door broods",
      a10d == "brood", f"{a10d} {o10d}")
TREATS.clear()
t = NOW
for _i in range(40):
    if not (ie._notes.get(D) or {}).get("goto"):
        break
    t += 1
    ie._advance_gotos(conn, fort_id, L10c, ROSTER, pid, [], t)
check("P10m he arrives and treats her ON ARRIVAL (once)",
      L10c[D] == ROOM and [c for _d, _p, c in TREATS] == ["Ill"]
      and all(p_ == S and d_ == D for d_, p_, _c in TREATS),
      f"{L10c[D]} {TREATS} "
      f"{[(e.get('applied'), e.get('doing')) for e in list(ie._decision_log)[-4:]]}"
      f" goto={(ie._notes.get(D) or {}).get('goto')}")
check("P10n she never walked; the call is cleared",
      L10c[S] == ROOM and not (ie._notes.get(S) or {}).get(
          "physician_call"))
# a second call that is busy
ie._notes.pop(D, None)
ie._notes.setdefault(D, {})["goto"] = {
    "dest": ROOM3, "dest_name": "x", "name": D_n, "stalls": 0,
    "started_min": NOW, "last_step_min": NOW, "last_step_tick": tick,
    "started_tick": tick, "purpose": "physician_call", "patient": Y,
    "patient_name": Y_n}
ie._PHYSICIAN_TREATED.clear()
ie._notes.get(S, {}).pop("physician_call", None)
a10e, o10e = captured(ie._execute, conn, fort_id, SNAP10,
                      {"intent": "seek_physician", "target": None,
                       "doing": None, "again_min": None},
                      {S: ROOM, D: ROOM2, pid: ROOM}, pid, [])
check("P10o a physician already answering another's call is busy: brood, "
      "logged", a10e == "brood" and "another" in o10e, f"{a10e} {o10e}")
HELD.clear()
for _c in (S, D, X):
    for t_ in ("Wounded", "Ill", "Feverish"):
        tte.remove_temp_trait(conn, _c, t_)

# ===========================================================================
print("\n--- P11: a walk is paused while its owner is mid-talk ---")
# ===========================================================================


def plain_goto(cid, dest, started_min, started_tick, purpose=None):
    ie._notes.setdefault(cid, {})["goto"] = {
        "dest": dest, "dest_name": "there", "name": "x", "stalls": 0,
        "started_min": started_min, "last_step_min": started_min - 1,
        "last_step_tick": started_tick - 1, "started_tick": started_tick,
        **({"purpose": purpose} if purpose else {})}


reset_notes()
PARLEY.clear()
PARLEY.add(S)
L11 = {S: ROOM, O: ROOM, D: ROOM, H: ROOM, pid: ROOM}
plain_goto(S, ROOM2, NOW - 1, tick - 1)
ie._pulse_tick["n"] = tick + 4
ie._advance_gotos(conn, fort_id, L11, ROSTER, pid, [], NOW)
ie._pulse_tick["n"] = tick + 5
ie._advance_gotos(conn, fort_id, L11, ROSTER, pid, [], NOW + 100)
check("P11a a soul in the parley is NOT stepped, and the walk is not ended",
      L11[S] == ROOM and ie._notes[S].get("goto")
      and ie._notes[S]["goto"].get("paused_min") == NOW,
      f"{L11[S]} {ie._notes[S].get('goto')}")
PARLEY.clear()
ie._pulse_tick["n"] = tick + 6
ie._advance_gotos(conn, fort_id, L11, ROSTER, pid, [], NOW + 101)
check("P11b when the talk ends she walks on",
      (L11[S] != ROOM or not ie._notes.get(S, {}).get("goto"))
      and "paused_min" not in (ie._notes.get(S, {}).get("goto") or {}),
      f"{L11[S]} {ie._notes.get(S)}")
check("P11c ...and the pause did not spend the walk's budget (100 minutes "
      "went by, she did not give up for being slow)",
      not any(e.get("applied") == "goto:too_far" for e in ie._decision_log))
# the scene's own walk is exempt
reset_notes()
PARLEY.add(S)
L11b = dict(L11)
L11b[S] = ROOM
ie._pulse_tick["n"] = tick + 7
plain_goto(S, ROOM2, NOW + 199, tick + 6, purpose="scene_walk")
ie._advance_gotos(conn, fort_id, L11b, ROSTER, pid, [], NOW + 200)
check("P11d the scene's OWN walk (scene_walk) is never paused",
      L11b[S] != ROOM, str(L11b[S]))
# a walk begun this very moment (depart_after_parley's instant step)
reset_notes()
L11c = dict(L11)
L11c[S] = ROOM
ie._pulse_tick["n"] = tick + 8
plain_goto(S, ROOM2, NOW, tick + 8)
ie._advance_gotos(conn, fort_id, L11c, ROSTER, pid, [], NOW)
check("P11e a walk begun THIS moment still takes its first step (the "
      "parley's departure, while she is still on its roster)",
      L11c[S] != ROOM, str(L11c[S]))
PARLEY.clear()
ie._pulse_tick["n"] = tick

# ===========================================================================
print("\n--- P12: an infant searcher no longer raises ---")
# ===========================================================================
reset_notes()
baby = member(Y, Y_n, age=0)
ROSTER12 = [mS, mO, baby]
ie._notes[Y] = {"search": {"t_cid": O, "t_name": O_n, "is_player": False,
                           "hostile": False, "rooms": [], "asked": [],
                           "steps": 0, "last_step_min": NOW - 1,
                           "started_min": NOW - 1, "last_step_tick": tick - 1,
                           "started_tick": tick - 1, "seeker_name": Y_n}}
raised = None
try:
    captured(ie._advance_searches, conn, fort_id,
             {S: ROOM, O: ROOM2, Y: ROOM, pid: ROOM}, ROSTER12, pid, [],
             NOW + 1)
except Exception as exc:        # noqa: BLE001
    raised = exc
check("P12a _advance_searches with an infant searcher does not raise",
      raised is None, repr(raised))
check("P12b ...and her search is broken off (not left running)",
      not (ie._notes.get(Y) or {}).get("search"))

# ===========================================================================
print("\n--- P13: a resolve the feet cannot honour is withheld ---")
# ===========================================================================
reset_notes()
oe.clear_self(conn, S)
HELD.clear()
near13, _far13 = ie._reach_split(conn, S)
target_room = next((d for d in main._destinations_for(conn, S)
                    if d.get("name") in (near13 or []) and d["id"] != ROOM
                    and ie._first_step(conn, ROOM, d["id"]) is not None),
                   None)
if target_room:
    dec13 = {"intent": "brood", "target": None, "doing": "x",
             "again_min": None,
             "resolve": {"place": target_room["name"], "here": False,
                         "minutes": 60, "because": "x"}}
    ie._notes[S] = {"search": {"t_cid": O, "t_name": O_n}}
    a13, o13 = captured(ie._execute, conn, fort_id, snap(mS), dict(dec13),
                        dict(L), pid, [])
    # seek-trail (2026-10-12): a word refused by her OWN search is parked
    # ("waits on the search") and taken up when the search ends - still no
    # self-order and no walk now.
    check("P13a with a search in progress the word is WITHHELD, no orphan "
          "self-order is written",
          oe.self_order(conn, S, NOW) is None
          and ("withheld" in o13 or "waits on the search" in o13)
          and not (ie._notes.get(S) or {}).get("goto"),
          f"{oe.self_order(conn, S, NOW)} {o13}")
    ie._notes[S] = {}
    L13 = dict(L)
    a13, o13 = captured(ie._execute, conn, fort_id, snap(mS), dict(dec13),
                        L13, pid, [])
    rec13 = oe.self_order(conn, S, NOW)
    check("P13b control: with no search the word is written and the walk "
          "begins", rec13 is not None
          and (ie._notes.get(S) or {}).get("goto"),
          f"{rec13} {o13}")
    oe.clear_self(conn, S)
else:
    print("  (note: S has no offered room to walk to — P13 skipped)")

# ===========================================================================
print("\n--- P14: a barred need walk meets the want where she stands ---")
# ===========================================================================
_real_door = ie._door_allows
ie._door_allows = lambda *a, **k: False


def barred_walk(purpose):
    reset_notes()
    ie._notes[S] = {"goto": {
        "dest": ROOM2, "dest_name": "Kitchen", "name": S_n,
        "stalls": ie.GOTO_STALL_MAX - 1, "started_min": NOW,
        "last_step_min": NOW - 1, "last_step_tick": tick - 1,
        "started_tick": tick, "purpose": purpose}}


from db import needs as _needs_p14

def _seed_live_energy(cid, val=40):
    _needs_p14.activate(conn, cid, NOW)
    conn.execute("MATCH (c:Character {id: $c}) SET c.needs_live = true, c.last_meal_min = 0",
                 {"c": cid})
    _needs_p14.set_level(conn, cid, NOW, energy=val)

def _energy_at(cid, t):
    return (_needs_p14.read(conn, cid, t) or {}).get("energy")

def _last_meal(cid):
    r = rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.last_meal_min, 0)", {"c": cid})
    return int(r[0][0]) if r else 0

FILLS.clear()
L14 = {S: ROOM, O: ROOM3, pid: ROOM3}
_seed_live_energy(S, 40)
barred_walk("eat")
_a, o14 = captured(ie._advance_gotos, conn, fort_id, L14, ROSTER, pid, [],
                   NOW + 1)
n14 = ie._notes.get(S, {})
# M1 vitals (2026-12-07): _apply_eat calls needs.eat directly (energy +EAT_ENERGY, stamps last_meal_min).
check("P14a a barred EAT walk: she takes bread where she stands (energy lifted, meal stamped)",
      (_energy_at(S, NOW + 1) or 0) >= 40 + _needs_p14.EAT_ENERGY - 1
      and _last_meal(S) == NOW + 1 and not n14.get("goto"),
      f"energy={_energy_at(S, NOW + 1)} meal={_last_meal(S)} {n14}")
check("P14b ...she is left alone a while (cooldown), no forced back-off "
      "needed", n14.get("next_after", 0) >= NOW + 1 + 5
      and not n14.get("forced_backoff"), str(n14))
FILLS.clear()
_seed_live_energy(S, 40)
barred_walk("rest")
captured(ie._advance_gotos, conn, fort_id, L14, ROSTER, pid, [], NOW + 1)
# M1 vitals + endeavours (2026-12-07): _apply_rest runs rest_mend endeavour (filling real energy
# directly) or falls back to _needs_fill when capped.
check("P14c a barred REST walk: she rests where she stands (energy filled)",
      (_energy_at(S, NOW + 1) or 0) > 40 or any(c == S and "energy" in k for c, _w, k in FILLS),
      f"energy={_energy_at(S, NOW + 1)} {FILLS}")
# the fallback itself failing: the forced lane backs off her
_real_eat = ie._apply_eat
ie._apply_eat = lambda *a, **k: "brood"
barred_walk("eat")
_a, o14b = captured(ie._advance_gotos, conn, fort_id, L14, ROSTER, pid, [],
                    NOW + 1)
check("P14d when even that cannot be done the forced lane backs off her an "
      "hour, and says so",
      ie._forced_backed_off(ie._notes[S], NOW + 2)
      and ie._notes[S]["forced_backoff"]["until"] == NOW + 1
      + ie.FORCED_BACKOFF_MIN and "backs off" in o14b, f"{ie._notes[S]} {o14b}")
ie._apply_eat = _real_eat
# the lane itself: the backed-off soul is skipped, the NEXT soul is forced.
# M1 (2026-12-07): Sims LEAGUE_FORCE retired in 3cf9c42f; vampire THIRST_FORCE is the live forced lane.
FORCED = []
_real_exec, _real_snapctx = ie._execute, ie._snapshot_context
_real_thirst, _real_prey = ie._thirst_of, ie._pick_prey
ie._execute = lambda conn_, fort_, ctx, dec, locs, pid_, ev: FORCED.append(
    (ctx["cid"], dec["intent"])) or "feed:ok"
ie._snapshot_context = lambda conn_, fort_, m, *a, **k: {
    "cid": m["cid"], "name": m["name"]}
ie._thirst_of = lambda conn_, cid, now_min: 5
ie._pick_prey = lambda conn_, cid, locs, roster, pid_, now_min, **kw: {
    "cid": pid_, "name": "Prey", "in_reach": True, "is_player": False, "willing": False}
LEAGUE = [(2.0, mS, "parched"), (1.0, mO, "parched")]
L14b = {S: ROOM, O: ROOM2, pid: ROOM3}
ie._notes.clear()
ok1, _o = captured(ie._needs_forced_lane, conn, fort_id, LEAGUE, L14b,
                   ROSTER, pid, [], NOW + 10)
check("P14e control: with nobody backed off the lane forces the first soul",
      ok1 is True and FORCED and FORCED[-1][0] == S, str(FORCED))
FORCED.clear()
ie._notes.clear()
ie._notes[S] = {"forced_backoff": {"until": NOW + 70, "min": NOW + 10,
                                   "tick": ie._pulse_tick["n"]}}
ok2, _o = captured(ie._needs_forced_lane, conn, fort_id, LEAGUE, L14b,
                   ROSTER, pid, [], NOW + 11)
check("P14f a backed-off soul is skipped (continue, not return): the next "
      "soul in the league is forced instead",
      ok2 is True and [c for c, _i in FORCED] == [O], str(FORCED))
FORCED.clear()
ok3, _o = captured(ie._needs_forced_lane, conn, fort_id, LEAGUE, L14b,
                   ROSTER, pid, [], NOW + 10 + ie.FORCED_BACKOFF_MIN + 1)
check("P14g ...and an hour on she is forced again",
      ok3 is True and FORCED and FORCED[0][0] == S, str(FORCED))
# a forced turn that throws must not repeat every pass
ie._notes.clear()


def _boom(*a, **k):
    raise RuntimeError("boom")


ie._execute = _boom
ok4, _o = captured(ie._needs_forced_lane, conn, fort_id, LEAGUE, L14b,
                   ROSTER, pid, [], NOW + 10)
check("P14h a forced turn that THROWS backs her off, so it cannot repeat "
      "every pass", ok4 is True
      and ie._forced_backed_off(ie._notes.get(S, {}), NOW + 11),
      str(ie._notes.get(S)))
ie._execute, ie._snapshot_context, ie._thirst_of, ie._pick_prey = (
    _real_exec, _real_snapctx, _real_thirst, _real_prey)
ie._door_allows = _real_door

# ===========================================================================
print("\n--- P15: advance_plot stages the next UNSTAGED beat ---")
# ===========================================================================
reset_notes()
day15 = de.date_of_abs(NOW)
th_id = de.create_willed_thread(conn, fort_id, "poison_plot",
                                {"cid": S, "name": S_n},
                                {"cid": O, "name": O_n}, day15)
if th_id:
    plan = de._thread_beat_plan({"id": th_id, "template_key": "poison_plot"})
    future = [i for i, (off, _t) in enumerate(plan) if off > 0]
    check("P15 setup: a willed poison_plot with future beats",
          len(future) >= 3, str(plan))
    ctx15 = dict(snap(mS), arc={"key": "poison_plot", "id": th_id})

    def advance():
        return captured(ie._execute, conn, fort_id, dict(ctx15),
                        {"intent": "advance_plot", "target": None,
                         "doing": "x", "again_min": None}, dict(L), pid,
                        [])

    def staged():
        return [i for i in range(len(plan))
                if de._event_exists(conn, f"{th_id}_b{i}")]

    a1, _o = advance()
    s1 = staged()
    a2, _o = advance()
    s2 = staged()
    a3, _o = advance()
    s3 = staged()
    check("P15a the first advance stages the first future beat",
          s1 == [future[0]] and a1 == "advance_plot", f"{a1} {s1}")
    check("P15b the SECOND stages the NEXT one — the plot does not stick on "
          "the first", s2 == future[:2] and a2 == "advance_plot",
          f"{a2} {s2}")
    check("P15c ...and the third the one after that",
          s3 == future[:3] and a3 == "advance_plot", f"{a3} {s3}")
else:
    print("  (note: no willed thread could be made in this world — P15 "
          "skipped)")

# ===========================================================================
print("\n--- P16: a resolve does not strip the purpose off this turn's walk ---")
# ===========================================================================
reset_notes()
oe.clear_self(conn, S)
HELD.clear()
food = rows(
    "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
    "-[:CONTAINS]->(rm:LocationNode) WHERE b.type = 'Structure' "
    "AND rm.type = 'Room' AND (lower(rm.name) CONTAINS 'kitchen' "
    "OR lower(rm.name) CONTAINS 'great hall' OR lower(rm.name) CONTAINS "
    "'pantry' OR lower(rm.name) CONTAINS 'buttery') "
    "RETURN rm.id, rm.name ORDER BY rm.name, rm.id LIMIT 1",
    {"fid": fort_id})
if food:
    FR, FRn = food[0]
    def _can_walk16(src, dst, locs):
        cur = src
        seen = {cur}
        for off in range(1, ie.GOTO_MAX_WALK_MIN):
            if cur == dst:
                return True
            step = ie._first_step(conn, cur, dst)
            if not step or step in seen:
                return False
            if not ie._door_allows(conn, S, step, NOW + off, locs):
                return False
            seen.add(step)
            cur = step
        return cur == dst

    # Any non-food room with an unbarred way to the food room will do; the resolve
    # carries the room's id (the duty-room form _execute honours), so the
    # test does not depend on the destinations cap.
    start16 = next((r for r, _n in fort_rooms if r != FR
                    and not any(k in str(room_name(r)).lower()
                                for k in ie._EAT_ROOM_WORDS)
                    and _can_walk16(r, FR, L)), None)
    if start16:
        main.character_locations[S] = start16
        L16 = dict(L)
        L16[S] = start16
        dec16 = {"intent": "eat", "target": None, "doing": None,
                 "again_min": None,
                 "resolve": {"place": FRn, "here": False, "room_id": FR,
                             "minutes": 60, "because": "the meal"}}
        _a16, _o16 = captured(ie._execute, conn, fort_id, snap(mS, L16),
                              dec16, L16, pid, [])
        g16 = (ie._notes.get(S) or {}).get("goto") or {}
        rec16 = oe.self_order(conn, S, NOW)
        check("P16a eat + a resolve to the same room: the walk is still "
              "the EAT walk (purpose kept)",
              _a16 == "eat:walk" and g16.get("purpose") == "eat"
              and g16.get("dest") == FR, f"{_a16} {g16} {_o16[-300:]}")
        check("P16b ...and her word still holds her in that room",
              rec16 is not None and rec16.get("room") == FR, str(rec16))
        FILLS.clear()
        _seed_live_energy(S, 40)
        tt = NOW
        for _i in range(40):
            if not (ie._notes.get(S) or {}).get("goto"):
                break
            tt += 1
            ie._advance_gotos(conn, fort_id, L16, ROSTER, pid, [], tt)
        check("P16c ...and on arrival she EATS (energy lifted, meal stamped)",
              L16[S] == FR and (_energy_at(S, tt) or 0) >= 40 + _needs_p14.EAT_ENERGY - 1
              and _last_meal(S) == tt,
              f"{L16[S]} vs {FR}; energy={_energy_at(S, tt)} meal={_last_meal(S)}/{tt}")
        oe.clear_self(conn, S)

        # ...and when her word names ANOTHER room than the one the eat lane picks
        # (the first food room by name - the Buttery - against "the Great Hall"):
        # her word wins the destination, the MEAL keeps its purpose.
        other16 = next((r for r, _n in fort_rooms if r not in (FR, start16)
                        and _can_walk16(start16, r, L)), None)
        if other16:
            reset_notes()
            L16b = dict(L)
            L16b[S] = start16
            main.character_locations[S] = start16
            dec16b = {"intent": "eat", "target": None, "doing": None,
                      "again_min": None,
                      "resolve": {"place": room_name(other16) or "there",
                                  "here": False, "room_id": other16,
                                  "minutes": 60, "because": "the meal"}}
            _a16b, _o16b = captured(ie._execute, conn, fort_id,
                                    snap(mS, L16b), dec16b, L16b, pid, [])
            g16b = (ie._notes.get(S) or {}).get("goto") or {}
            check("P16d her word names another room: she walks to HER room, "
                  "and the walk is still the EAT walk",
                  g16b.get("dest") == other16 and g16b.get("purpose") == "eat",
                  f"{_a16b} {g16b} {_o16b[-300:]}")
            FILLS.clear()
            _seed_live_energy(S, 40)
            tt = NOW
            for _i in range(60):
                if not (ie._notes.get(S) or {}).get("goto"):
                    break
                tt += 1
                ie._advance_gotos(conn, fort_id, L16b, ROSTER, pid, [], tt)
            check("P16e ...and on arrival there she EATS (energy lifted, meal stamped)",
                  L16b[S] == other16 and (_energy_at(S, tt) or 0) >= 40 + _needs_p14.EAT_ENERGY - 1
                  and _last_meal(S) == tt,
                  f"{L16b[S]} vs {other16}; energy={_energy_at(S, tt)} meal={_last_meal(S)}/{tt}")
            oe.clear_self(conn, S)
    else:
        print("  (note: no non-food room joined to the food room — P16 "
              "skipped)")
else:
    print("  (note: no kitchen / great hall in this castle — P16 skipped)")

# --- done ---------------------------------------------------------------------
pe.treat_patient = _real_treat
ie._needs_fill = _real_fill
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
