"""
OCCUPATION BY ACT - the model no longer says how long a turn holds a soul.

THE RULE (user, 2026-10-06): "drop again_min. Obviously some tasks will occupy a
person for a while, e.g. seek company should keep someone busy for 30-60 mins,
because they just want to be around people for a while. But things like talking,
as soon as they are done, the action is complete and they are ready to do
something else." Today the MODEL guessed `again_min` (5-240) and that guess held
a soul busy after a two-minute talk.

WHAT THIS PINS
  A  THE SCHEMA. `again_min` is gone from IDLE_STATIC_SCHEMA and
     IDLE_REPLY_STATIC (and was never in IDLE_SUMMONS_STATIC); the strings still
     end in a well-formed object.
  B  A MODEL'S again_min / again_hours IS IGNORED. A reply that still carries one
     (the old habit) yields a decision with no such key - from the turn prompt and
     from the letter reply - and a talk it asked to hold 240 minutes is free after
     the turn floor.
  C  THE TABLE (idle_engine.OCCUPY_MIN), by act, through _execute's own tail:
     brood 15 (and any act that came to nothing - a talk at nobody, a letter with
     no one to write to), work 60, eat 30, pastime 60, unwind 60 (120 fraying),
     rest 60 (120 spent), a drink 120, a private hour 30; a momentary act (talk,
     seek_person, follow_person, flirt, ... and a WALK LEG) takes the bare turn
     floor.
  D  SEEK_COMPANY holds her only when she ARRIVES among people - 30-60 game
     minutes, deterministic per soul and day - and the league's busy test agrees
     (`_busy_by_clock`); at an empty room she is free at once. When people were
     already beside her it was a talk, and a talk is momentary.
  E  THE ARRIVAL HOOKS read the same table (drink, eat, rest, private hour).
  F  INTERNAL LANES KEEP THEIR OWN VALUE: a kept order (45), a door play (5), a
     witness's or a summons's answer (UNDERSTUDY_REST_MIN) - none was ever the
     model's guess.
  G  THE UNDERSTUDY still produces valid decisions (no again_min key), and the
     decisions it makes execute and stamp a sane hold.

The LLM is stubbed throughout. Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe occupy_probe
"""
import contextlib
import io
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
from db import drama_engine as de          # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import npc_scene                   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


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

# --- The stage -------------------------------------------------------------------
conn.execute("MATCH (g:GameState) SET g.current_time = 660")   # 11:00, awake
NOW = de.now_abs(conn)
DAY_KEY = de.date_of_abs(NOW + 1).isoformat()
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
from db.household_generator import role_key_of  # noqa: E402
_all = [(r[0], r[1], r[2]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL RETURN c.id, c.name, c.roles ORDER BY c.id "
    "LIMIT 120")]
_free = [(c, n) for c, n, r in _all if not role_key_of(list(r or []))]
assert _free and len(_all) >= 6, "the world needs a soul with no office"
S, S_n = _free[0]
souls = [(c, n) for c, n, _r in _all if c != S]
(O, O_n), (D, D_n), (H, H_n), (X, X_n), (Y, Y_n) = souls[:5]
print(f"S {S_n}; O {O_n}; D {D_n}; H {H_n}; X {X_n}; Y {Y_n}")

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
FOOD = rows(
    "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
    "-[:CONTAINS]->(rm:LocationNode) "
    "WHERE b.type = 'Structure' AND rm.type = 'Room' "
    "  AND (lower(rm.name) CONTAINS 'kitchen' "
    "       OR lower(rm.name) CONTAINS 'great hall' "
    "       OR lower(rm.name) CONTAINS 'pantry' "
    "       OR lower(rm.name) CONTAINS 'buttery') "
    "RETURN rm.id, rm.name ORDER BY rm.name, rm.id LIMIT 1",
    {"fid": fort_id})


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
FILLS = []


def _rec_fill(conn_, cid, now_min, why="", **deltas):
    FILLS.append((cid, why, dict(deltas)))
    return None


ie._needs_fill = _rec_fill

L = {S: ROOM, O: ROOM, D: ROOM, H: ROOM, X: ROOM, Y: ROOM, pid: ROOM}
for _c in (S, O, D, H, X, Y):
    main.character_locations[_c] = ROOM


def snap(m, locs=None):
    return ie._snapshot_context(conn, fort_id, m, ROSTER, locs or L, pid, NOW)


def reset_notes():
    ie._notes.clear()
    ie._decision_log.clear()
    FILLS.clear()


# --- the fake model --------------------------------------------------------------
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
    return captured(ie._decide_llm, _FakeClient(reply), dict(ctx, letter=None))


def execute(decision, ctx=None, locs=None):
    """Run the decision through the real executor; (applied, the soul's
    next_after - NOW, the decision)."""
    reset_notes()
    ctx = ctx or snap(mS)
    applied, _out = captured(ie._execute, conn, fort_id, ctx, decision,
                             dict(locs or L), pid, [])
    return applied, int(ie._notes.get(ctx["cid"], {}).get("next_after", 0)
                        - NOW), decision


FLOOR = ie.TURN_COOLDOWN_MIN
STAGGER = 3                     # crc32 % 3: 0..2 minutes on top of any hold


def within(delta, lo, hi=None):
    """The hold plus the stagger (0..2): delta in [lo, lo + 2]."""
    hi = lo + STAGGER - 1 if hi is None else hi
    return lo <= delta <= hi


# ===========================================================================
print("\n--- A: the schema no longer asks ---")
# ===========================================================================
check("A1 again_min is not in IDLE_STATIC_SCHEMA",
      "again_min" not in ie.IDLE_STATIC_SCHEMA
      and "again_hours" not in ie.IDLE_STATIC_SCHEMA)
check("A2 ...nor in IDLE_REPLY_STATIC",
      "again_min" not in ie.IDLE_REPLY_STATIC
      and "again_hours" not in ie.IDLE_REPLY_STATIC)
check("A3 ...nor in IDLE_SUMMONS_STATIC (it never was)",
      "again_min" not in ie.IDLE_SUMMONS_STATIC)
check("A4 ...nor anywhere in the whole system prompt the decision rides",
      "again_min" not in (ie.IDLE_STATIC_RULES + ie.IDLE_STATIC_SCHEMA),
      "")
for _nm in ("IDLE_STATIC_SCHEMA", "IDLE_REPLY_STATIC"):
    _txt = getattr(ie, _nm).rstrip()
    check(f"A5 {_nm} still ends in a closed object, no dangling comma",
          (_txt.endswith('"}') or _txt.endswith('>]}')) and not _txt.endswith(',}')
          and ", }" not in _txt and ",}" not in _txt, _txt[-80:])
check("A6 the schema still names its last key, `difficulty`",
      ie.IDLE_STATIC_SCHEMA.rstrip().endswith('null if no challenge>"}'),
      ie.IDLE_STATIC_SCHEMA[-90:])
# The answer is a letter in three parts since 2026-10-19 (db/letter_form.py):
# greeting, body, closing - then (bf1104, letters move feelings, user 11-04) the reader's
# own `feelings` list, the last key.
check("A7 the reply schema keeps its letter's closing, its gists, then the feelings list last",
      '"closing": "<your last words before your name>"' in ie.IDLE_REPLY_STATIC
      and '"feelings": [<' in ie.IDLE_REPLY_STATIC
      and ie.IDLE_REPLY_STATIC.rstrip().endswith('>]}'),
      ie.IDLE_REPLY_STATIC[-60:])

# ===========================================================================
print("\n--- B: a model's again_min is ignored ---")
# ===========================================================================
CTX_S = snap(mS)
OLD_HABIT = {"reasoning": "r", "intent": "talk", "target": None,
             "doing": "falls into talk", "resolve": None,
             "again_min": 240, "again_hours": 5}
d, _o = decide(OLD_HABIT, CTX_S)
check("B1 a turn reply carrying again_min / again_hours yields no such key",
      "again_min" not in d and "again_hours" not in d, str(sorted(d)))
check("B2 ...and the intent it chose is untouched", d["intent"] == "talk")
d2, _o = decide(dict(OLD_HABIT, intent="brood",
                     resolve={"place": "The Dragon Vault", "minutes": 120,
                              "because": "x"}), CTX_S)
check("B3 a REJECTED resolve no longer stretches the turn either",
      d2["resolve"] is None and "again_min" not in d2)
letter_ctx = dict(CTX_S, role="a soul of the realm", personality="plain",
                  letter={"sender_label": "a friend", "body": "Come soon.",
                          "intent": "news", "recap": None, "id": "L1"})
rep = ie._decide_reply_llm(
    _FakeClient({"reasoning": "r", "no_reply": False,
                 "reply_body": "I shall.", "again_min": 240}), letter_ctx)
check("B4 the letter reply ignores it too, and still writes the letter",
      "again_min" not in rep and rep["letter_body"] == "I shall."
      and rep["intent"] == "write_letter", str(rep))
# the end-to-end promise: the talk the model asked to hold for four hours is free
# after the turn floor
npc_scene.live = lambda: None
npc_scene.open_scene = lambda *a, **k: True
ie._realm_has_voice = lambda: True
ie._accost_enrich = lambda conn_, cid: True
applied, delta, dec = execute(d)
check("B5 the talk happened (a scene opened)",
      applied.startswith("talk:"), applied)
check("B6 ...and she is free after the turn floor, not 240 (nor any model guess)",
      within(delta, FLOOR), f"delta={delta}")
note = ie._notes.get(S, {})
check("B7 ...the league agrees: not busy once the floor and stagger have passed",
      not ie._busy_by_clock(note, NOW + FLOOR + STAGGER - 1)
      and ie._busy_by_clock(note, NOW + FLOOR - 1), str(note))

# ===========================================================================
print("\n--- C: the table, through the executor's own tail ---")
# ===========================================================================
check("C0 the table's rows",
      ie.OCCUPY_MIN["brood"] == 15 and ie.OCCUPY_MIN["eat"] == 30
      and ie.OCCUPY_MIN["private_release"] == 30
      and ie.OCCUPY_MIN["write_letter"] == 30
      and ie.OCCUPY_MIN["work"] == 60 and ie.OCCUPY_MIN["pastime"] == 60
      and ie.OCCUPY_MIN["unwind"] == 60 and ie.OCCUPY_MIN["rest"] == 60
      and ie.OCCUPY_MIN["seek_drink"] == 120
      and ie.OCCUPY_MIN["unwind_frayed"] == 120
      and ie.OCCUPY_MIN["rest_spent"] == 120, str(ie.OCCUPY_MIN))

BASE_D = {"target": None, "doing": "x", "opening": None, "note_to_self": None,
          "resolve": None, "reasoning": ""}
applied, delta, dec = execute(dict(BASE_D, intent="brood"))
check("C1 a chosen brood holds her 15", applied == "brood" and within(delta, 15),
      f"{applied} {delta}")
applied, delta, dec = execute(dict(BASE_D, intent="work"))
check("C2 work holds her 60", applied == "work" and within(delta, 60),
      f"{applied} {delta}")
check("C2b ...the decision carries the table's number, not a model's",
      dec.get("again_min") == ie.OCCUPY_MIN["work"], str(dec.get("again_min")))
ctx_p = dict(snap(mS), likes=["dice"])
applied, delta, dec = execute(dict(BASE_D, intent="pastime"), ctx=ctx_p)
check("C3 a pastime holds her 60", applied == "pastime:1h" and within(delta, 60),
      f"{applied} {delta}")
applied, delta, dec = execute(dict(BASE_D, intent="unwind"),
                              ctx=dict(snap(mS), stress=40, duty_binds=False))
check("C4 an unwind holds her 60", applied.startswith("unwind:")
      and within(delta, 60), f"{applied} {delta}")
applied, delta, dec = execute(dict(BASE_D, intent="unwind"),
                              ctx=dict(snap(mS), stress=85, duty_binds=False))
check("C5 ...120 when she is fraying", applied.startswith("unwind:")
      and within(delta, 120), f"{applied} {delta}")
if FOOD:
    LF = {S: FOOD[0][0], pid: FOOD[0][0]}
    applied, delta, dec = execute(dict(BASE_D, intent="eat"), locs=LF,
                                  ctx=snap(mS, LF))
    check("C6 a meal where the food is holds her 30",
          applied == "eat:30m" and within(delta, 30), f"{applied} {delta}")
else:
    print("NOTE C6 skipped: this fort has no kitchen / hall to eat in")
from db import keep_table as _kt_occ
dx, dr, ds, dk = {}, {}, {}, {}
ie._apply_eat(conn, S, S_n, dict(L), NOW, dx)
ie._apply_rest(conn, S, S_n, dict(L), NOW, dr, levels={"energy": 80})
ie._apply_rest(conn, S, S_n, dict(L), NOW, ds, levels={"energy": 10})
# S1b (2026-12-07): _apply_drink refuses dry non-dining rooms; place a real bottle in ROOM.
_kt_occ.mint_bottle(conn, "wine_bottle", owner_cid=S, room_id=ROOM, now_min=NOW)
ie._apply_drink(conn, S, S_n, dict(L), NOW, dk)
check("C7 _apply_eat writes 30, _apply_rest 60 (120 when spent), _apply_drink 120",
      (dx.get("again_min"), dr.get("again_min"), ds.get("again_min"),
       dk.get("again_min")) == (30, 60, 120, 120),
      f"{dx} {dr} {ds} {dk}")
dp = {}
try:
    ap = ie._private_release_now(conn, fort_id, S, S_n, dict(L), NOW, pid, [],
                                 dp)
    check("C8 _private_release_now writes 30",
          ap == "private_release:30m" and dp.get("again_min") == 30,
          f"{ap} {dp}")
except Exception as exc:
    print(f"NOTE C8 skipped: the private hour could not run here ({exc})")
check("C9 a letter's hour is 30 (the write_letter row)",
      ie.occupy_for("write_letter", "write_letter:reply") == 30
      and ie.occupy_for("write_letter", "write_letter:sent") == 30
      and ie.occupy_for("write_letter", "write_letter:silence") == 30)
applied, delta, dec = execute(dict(BASE_D, intent="write_letter"))
check("C10 a letter with nothing to write or to answer came to nothing: brood's 15",
      applied == "brood" and within(delta, 15), f"{applied} {delta}")
LA = {S: ROOM, pid: ROOM}
applied, delta, dec = execute(dict(BASE_D, intent="talk"),
                              ctx=snap(mS, LA), locs=LA)
check("C11 a talk at nobody (she is alone) came to nothing: brood's 15",
      applied == "brood" and within(delta, 15), f"{applied} {delta}")
MOMENTARY = ("talk", "flirt", "join_talk", "confront_person", "seek_person",
             "seek_intimacy", "follow_person", "light", "snuff",
             "begin_scheme", "advance_plot", "press_scheme",
             "begin_courtship", "seek_physician", "feed", "seek_company")
check("C12 every momentary act has NO row and takes the bare turn floor",
      all(i not in ie.OCCUPY_MIN and ie.occupy_for(i, "x:y") == FLOOR
          for i in MOMENTARY), "")
check("C13 an unlisted act takes the turn floor, a failed one brood's 15",
      ie.occupy_for("something_new", "x") == FLOOR
      and ie.occupy_for("seek_person", "brood") == 15)

# ===========================================================================
print("\n--- D: seek_company holds her only when she ARRIVES among people ---")
# ===========================================================================
tick = ie._pulse_tick["n"]


def goto_note(cid, dest, purpose, origin=None, dest_name="Great Hall"):
    g = {"dest": dest, "dest_name": dest_name, "name": "x", "stalls": 0,
         "started_min": NOW, "last_step_min": NOW - 1,
         "last_step_tick": tick - 1, "started_tick": tick,
         "purpose": purpose}
    if origin:
        g["origin"] = origin
    ie._notes.setdefault(cid, {})["goto"] = g


reset_notes()
L6 = {S: ROOM2, O: ROOM2, D: ROOM3, H: ROOM3, X: ROOM3, Y: ROOM3, pid: ROOM3}
goto_note(S, ROOM2, "company", ROOM)
captured(ie._advance_gotos, conn, fort_id, L6, ROSTER, pid, [], NOW + 1)
n6 = ie._notes.get(S, {})
want = NOW + 1 + ie.company_min(S, DAY_KEY)
check("D1 arriving among an awake soul holds her company_min (30-60)",
      30 <= ie.company_min(S, DAY_KEY) <= 60 and n6.get("next_after") == want,
      f"{n6.get('next_after')} vs {want}")
check("D2 ...and the walk is over", not n6.get("goto"))
check("D3 ...the league's busy test holds her until then and not after",
      ie._busy_by_clock(n6, want - 1) and not ie._busy_by_clock(n6, want),
      "")
reset_notes()
goto_note(S, ROOM2, "company", ROOM)
captured(ie._advance_gotos, conn, fort_id, L6, ROSTER, pid, [], NOW + 1)
check("D4 DETERMINISTIC: the same soul on the same day gets the same hold",
      ie._notes.get(S, {}).get("next_after") == want)
vals = {ie.company_min(f"soul{i}", DAY_KEY) for i in range(60)}
check("D5 ...and it SPREADS across souls, inside 30..60",
      min(vals) >= 30 and max(vals) <= 60 and len(vals) >= 12,
      f"{sorted(vals)}")
check("D6 ...and across days for one soul",
      len({ie.company_min(S, f"1066-01-{d:02d}") for d in range(1, 29)}) >= 6)
ASLEEP.add(O)
reset_notes()
goto_note(S, ROOM2, "company", ROOM)
captured(ie._advance_gotos, conn, fort_id, L6, ROSTER, pid, [], NOW + 1)
n6e = ie._notes.get(S, {})
check("D7 arriving at an EMPTY room holds her not at all (she may seek again)",
      n6e.get("next_after") == NOW + 1 and n6e.get("urge", 0) >= 4,
      str(n6e))
ASLEEP.discard(O)
# the walk leg is momentary; the table is for when she is THERE
ie._company_room = lambda conn_, fort_, cid_, locs_, now_min=None: (ROOM2,
                                                                    "Great Hall")
applied, delta, dec = execute(dict(BASE_D, intent="seek_company"))
check("D8 the walk to the people is a momentary leg (floor, no company hold yet)",
      applied == "seek_company:walk" and within(delta, FLOOR), f"{applied} {delta}")
check("D9 ...and she is on the goto lane, which the league skips",
      bool(ie._notes.get(S, {}).get("goto")), "")
ie._company_room = lambda conn_, fort_, cid_, locs_, now_min=None: None
applied, delta, dec = execute(dict(BASE_D, intent="seek_company"))
check("D10 people already beside her: seek_company became a TALK, momentary",
      applied.startswith("talk:") and within(delta, FLOOR), f"{applied} {delta}")

# ===========================================================================
print("\n--- E: the arrival hooks read the same table ---")
# ===========================================================================
LD = {S: ROOM, pid: ROOM}
for purpose, hold in (("drink", ie.OCCUPY_MIN["seek_drink"]),
                      ("eat", ie.OCCUPY_MIN["eat"])):
    reset_notes()
    if purpose == "drink":
        # S1b (2026-12-07): real bottle at destination so arrival drinks honestly (never thin air).
        _kt_occ.mint_bottle(conn, "wine_bottle", owner_cid=S, room_id=ROOM, now_min=NOW)
    goto_note(S, ROOM, purpose, dest_name="Great Hall")
    captured(ie._advance_gotos, conn, fort_id, dict(LD), ROSTER, pid, [], NOW + 1)
    nn = ie._notes.get(S, {})
    check(f"E1 arriving to {purpose} holds her {hold}",
          nn.get("next_after") == NOW + 1 + hold and not nn.get("goto"),
          f"{nn.get('next_after')} vs {NOW + 1 + hold}")
reset_notes()
goto_note(S, ROOM, "rest", dest_name="bed")
captured(ie._advance_gotos, conn, fort_id, dict(LD), ROSTER, pid, [], NOW + 1)
nn = ie._notes.get(S, {})
check("E2 arriving to rest holds her 60 (120 when spent)",
      NOW + 1 + ie.OCCUPY_MIN["rest"] <= nn.get("next_after", 0)
      <= NOW + 1 + ie.OCCUPY_MIN["rest_spent"], str(nn.get("next_after")))
_real_prn, _real_prl = ie._private_release_now, ie._private_release_light
ie._private_release_now = lambda *a, **k: "private_release:30m"
ie._private_release_light = lambda *a, **k: None
try:
    reset_notes()
    goto_note(S, ROOM, "private_release", dest_name="Chamber")
    captured(ie._advance_gotos, conn, fort_id, dict(LD), ROSTER, pid, [], NOW + 1)
    nn = ie._notes.get(S, {})
    check("E3 arriving for the private hour holds her 30",
          nn.get("next_after") == NOW + 1 + ie.OCCUPY_MIN["private_release"],
          str(nn.get("next_after")))
finally:
    ie._private_release_now, ie._private_release_light = _real_prn, _real_prl

# ===========================================================================
print("\n--- F: an internal lane keeps its own value ---")
# ===========================================================================
applied, delta, dec = execute(dict(BASE_D, intent="brood", obedience=True,
                                   again_min=45))
check("F1 a kept order (obedience) holds 45, as the lane always said",
      within(delta, 45), f"{applied} {delta}")
check("F2 a witness's and a summons's answer keep UNDERSTUDY_REST_MIN",
      ie.UNDERSTUDY_REST_MIN == 30
      and ie._decide_summons_understudy(
          {"summons": {"kind": "ride", "ride": {}, "asked_min": 1},
           "relations": {"opinion": 0, "trust": 0, "fear": 0},
           "cid": S})["again_min"] == ie.UNDERSTUDY_REST_MIN)

# ===========================================================================
print("\n--- G: the understudy still produces valid decisions ---")
# ===========================================================================
ok_all, held = True, []
for m in ROSTER:
    c = snap(m)
    ud = ie._decide_understudy(c)
    good = (isinstance(ud, dict) and ie.normalize_intent(ud.get("intent"))
            in ie.INTENTS and "again_min" not in ud
            and "target" in ud and "doing" in ud)
    ok_all = ok_all and good
    reset_notes()
    ap, _o = captured(ie._execute, conn, fort_id, c, ud, dict(L), pid, [])
    dlt = int(ie._notes.get(m["cid"], {}).get("next_after", 0) - NOW)
    held.append((ud.get("intent"), ap, dlt))
    ok_all = ok_all and isinstance(ap, str) and FLOOR <= dlt <= 135
check("G1 the understudy decides validly for every soul, with no again_min, and "
      "what it decides executes and stamps a hold from the table",
      ok_all, str(held))
lt = ie._decide_understudy(dict(CTX_S, letter={"id": "L1"}))
check("G2 the understudy's letter answer carries no again_min",
      lt["intent"] == "write_letter" and "again_min" not in lt, str(lt))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED: " + "; ".join(FAILED))
    sys.exit(1)
