"""
NPC bribe probe - a soul may buy her way out (seek-trail, 2026-10-12).

THE LAWS THIS PINS (the user, 2026-10-12: NPCs must be able to commit bribery)
------------------------------------------------------------------------------
The player's bribe (parley_turn, `trade_side_effects`) stays PLAYER-ONLY by
standing law. This is the separate, MECHANICAL idle lane: idle_engine._bribe_offers
(the one place that decides, read by the snapshot and again by _execute) and
idle_engine._execute_bribe (the parley's own bribery dice, no model call).
  G  THE GATE   `bribe` is in INTENTS and BRIBE_INTENTS; CRIME_INTENTS is
     UNCHANGED (npc_crime_probe pins it to three). The real decision path
     (_decide_llm with a fake model) keeps it for a soul it is offered to and
     demotes it to brood for any other. The menu line is the orchestrator's.
  O  THE OFFER  only with MOTIVE (an open case against her whose accuser - or
     an officer - is beside her; or a deed of hers a living soul saw and has
     not pressed), the bribee BESIDE her and GROWN, never the lord, and coin in
     her purse (12 at least). The gravest matter first. A matter tried a day
     ago is not offered again; one taken never is.
  X  THE ACT    success moves min(purse, 12 + 10 * severity) pence, lapses the
     case (and undoes the accuser's press) or silences the witness, and records
     NO deed. Failure keeps the coin, stings the bribee, records a BRIBERY deed
     when the bribee is an officer, and a witness presses at once. The d100 is
     keyed, so the same attempt rolls the same.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe npc_bribe_probe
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
from db import challenge as ch               # noqa: E402
from db import crime_actions as ca           # noqa: E402
from db import deeds                         # noqa: E402
from db import drama_engine as de            # noqa: E402
from db import idle_engine as ie             # noqa: E402
from db import justice_engine as je          # noqa: E402
from db import sneak_state                   # noqa: E402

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


conn = main.conn

# ===========================================================================
# G - the gate (static)
# ===========================================================================
check("G1 bribe is a decidable intent (INTENTS) and BRIBE_INTENTS names it",
      "bribe" in ie.INTENTS and tuple(ie.BRIBE_INTENTS) == ("bribe",))
check("G2 CRIME_INTENTS is untouched (npc_crime_probe pins three)",
      tuple(ie.CRIME_INTENTS) == ("steal", "strike", "pick_lock")
      and "bribe" not in ie.CRIME_INTENTS)
check("G3 a bribe holds a soul half an hour (OCCUPY_MIN)",
      ie.OCCUPY_MIN.get("bribe") == 30)
check("G4 the shared static prefix never names it - it rides the per-soul "
      "choices", "- bribe:" not in ie.IDLE_STATIC_RULES)
check("G5 a bribe is a ledger kind of its own (not routine); no canned 'wanted but did not' line",
      "bribe" not in ie._LEDGER_ROUTINE and not hasattr(ie, "_demoted_memory"))
_main_src = open(os.path.join(os.path.dirname(__file__), "..", "main.py"),
                 encoding="utf-8").read()
check("G6 the player's side never reads bribe_offer",
      "bribe_offer" not in _main_src)

# ===========================================================================
# The stage
# ===========================================================================
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
souls = [(r[0], r[1]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL RETURN c.id, c.name ORDER BY c.id LIMIT 80")]
assert len(souls) >= 10, "the world needs ten souls"
(A, A_n), (M, M_n), (O, O_n), (W, W_n), (B, B_n), (Q, Q_n) = souls[:6]
POOL = [s[0] for s in souls]
print(f"briber {A_n}; accuser {M_n}; officer {O_n}; witness {W_n}")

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
ROOM2 = next((r for r in room_ids if r != ROOM), None)
check("stage: two rooms in the keep", bool(ROOM and ROOM2), f"{ROOM} {ROOM2}")

NOW = de.now_abs(conn)
TODAY, _tm = de.game_clock(conn)


def _years_ago(years):
    try:
        return TODAY.replace(year=TODAY.year - years)
    except ValueError:           # a 29 February
        return TODAY.replace(year=TODAY.year - years, day=28)


def set_traits(cid, vis=(), hid=()):
    conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $v, "
                 "c.hidden_traits = $h", {"id": cid, "v": list(vis),
                                          "h": list(hid)})


def set_gold(cid, g):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gold = $g",
                 {"id": cid, "g": int(g)})


def gold_of(cid):
    return int(rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)",
                    {"id": cid})[0][0])


def set_age(cid, years):
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                 {"id": cid, "d": _years_ago(years)})


def opinion_of(a, b):
    r = rows("MATCH (x:Character {id: $a})-[e:OPINION_OF]->"
             "(y:Character {id: $b}) RETURN e.score", {"a": a, "b": b})
    return int(r[0][0] or 0) if r else 0


def member(cid):
    r = rows("MATCH (c:Character {id: $id}) RETURN c.name, c.dob, "
             "c.visible_traits, c.hidden_traits", {"id": cid})[0]
    return {"cid": cid, "name": r[0], "role_key": None, "rank": "low",
            "gender": "", "traits": set((r[2] or []) + (r[3] or [])),
            "is_placeholder": False, "age": 30, "dob": r[1], "roles": []}


for _c in POOL:
    set_traits(_c)
    set_gold(_c, 300)
    set_age(_c, 30)

# the patches (npc_crime_probe's): everyone awake, no parley, no riders
ie._is_asleep = lambda m, hour, day_key: False
ie._parley_members = lambda: set()
ie._journey_riders = lambda: set()
de.live_overrides = lambda conn_, fort_: {}
sneak_state._observer_state = lambda m, hour, day_key: {
    "asleep": False, "on_watch": False, "traits": m.get("traits") or set()}
# O is the officer of the law (the role catalogue is not this probe's subject)
ca.is_officer = lambda conn_, t: (
    (t.get("id") if isinstance(t, dict) else t) == O)
# capture the plan notes (each side's own memory text)
NOTES = []
_real_note = ie._write_plan_note
ie._write_plan_note = lambda conn_, cid, text, now_min, kind="status": \
    NOTES.append((cid, text))

mA, mM, mO, mW, mB = (member(x) for x in (A, M, O, W, B))
ROSTER = [mA, mM, mO, mW, mB]
ie._roster_hint = lambda conn_, fort_: ROSTER
L = {A: ROOM, M: ROOM, O: ROOM, W: ROOM, B: ROOM, pid: ROOM}


def offers(m=None, roster=None, loc=None, at=None):
    return ie._bribe_offers(conn, m or mA, roster or ROSTER, loc or L, pid,
                            NOW if at is None else at)


# ===========================================================================
# O - the offer
# ===========================================================================
o = offers()
check("O1 no motive (no case, no deed) -> nothing offered",
      o["choices"] == [], str(o))

CASE = je.mint_case(conn, "ev_bribe_probe_1", "theft", A, accuser_id=M,
                    victim_id=M, fort_id=fort_id, minted_minute=NOW,
                    state="accused")
THEFT_SEV = ie._bribe_severity("theft")
o = offers()
check("O2 an open case against her, the accuser beside -> offered, bribee the "
      "accuser, stake 'against', the matter the written noun phrase",
      o["choices"] == ["bribe"] and o["bribee"]["cid"] == M
      and o["stake"] == "against" and o["kind"] == "case"
      and o["matter"] == "the theft" and o["severity"] == THEFT_SEV
      and not o["officer"], str(o))
o = offers(loc={**L, M: ROOM2, O: ROOM2})
check("O3 the accuser not beside her and no officer -> nothing",
      o["choices"] == [], str(o))
o = offers(loc={**L, M: ROOM2, O: ROOM})
check("O4 ...an officer of the law beside her will do",
      o["choices"] == ["bribe"] and o["bribee"]["cid"] == O
      and o["officer"] is True, str(o))
set_gold(A, 11)
check("O5 under 12 pence she has no offer", offers()["choices"] == [])
set_gold(A, 12)
check("O5b ...12 pence is enough", offers()["choices"] == ["bribe"])
set_gold(A, 300)
set_age(A, 10)
check("O6 a child is never offered it", offers(m=member(A))["choices"] == [])
set_age(A, 30)
set_age(M, 10)
o = offers(loc={**L, O: ROOM2})
check("O7 a child is never the bribee", o["choices"] == [], str(o))
set_age(M, 30)
je._set_case(conn, CASE, accuser_id=pid)
o = offers(loc={**L, O: ROOM2})
check("O8 the lord is never the bribee (an accuser who is the lord, beside "
      "her)", o["choices"] == [], str(o))
je._set_case(conn, CASE, accuser_id=M)
je._set_case(conn, CASE, state="grievance")
check("O9 a grievance nobody has pressed is not an open case against her",
      offers(loc={**L, O: ROOM2})["choices"] == [])
je._set_case(conn, CASE, state="accused")

# the tried note
KEY = f"case|{CASE}|{M}"
ie._notes.pop(A, None)
ie._notes.setdefault(A, {})["bribed"] = {KEY: NOW}
check("O10 a matter tried today is not offered to the same bribee again",
      offers(loc={**L, O: ROOM2})["choices"] == [])
check("O10b ...a day on, it is",
      offers(loc={**L, O: ROOM2}, at=NOW + 1440)["choices"] == ["bribe"])
ie._notes[A]["bribed"] = {KEY: ie._BRIBE_DONE}
check("O10c ...a bribe TAKEN is never offered again",
      offers(loc={**L, O: ROOM2}, at=NOW + 10 * 1440)["choices"] == [])
ie._notes.pop(A, None)

# (b) a witness
je._set_case(conn, CASE, state="lapsed")
DEED = deeds.record(conn, "assault", A, victim_id=B, place_id=ROOM,
                    minute=NOW, witnesses=[W])
dd = deeds.get(conn, DEED) or {}
check("stage: an assault deed with a crime, seen by W",
      bool(dd.get("crime_key")) and deeds.via_of(conn, W, DEED) == "saw",
      str(dd))
ASSAULT_SEV = ie._bribe_severity(dd.get("crime_key"))
o = offers(loc={**L, M: ROOM2, O: ROOM2, B: ROOM2})
check("O11 a deed of hers a living soul SAW and has not pressed -> offered, "
      "bribee the witness, stake 'favour'",
      o["choices"] == ["bribe"] and o["bribee"]["cid"] == W
      and o["kind"] == "witness" and o["stake"] == "favour"
      and o["deed_id"] == DEED and o["matter"] == "the assault", str(o))
deeds.set_pressed(conn, W, DEED)
check("O12 ...once they have pressed it, nothing",
      offers(loc={**L, M: ROOM2, O: ROOM2, B: ROOM2})["choices"] == [])
conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
             "SET r.pressed = false", {"c": W, "d": DEED})
je._set_case(conn, CASE, state="accused")
o = offers()
want = M if THEFT_SEV >= ASSAULT_SEV else W
check("O13 two matters at once: the gravest first "
      f"(theft {THEFT_SEV}, assault {ASSAULT_SEV})",
      o["choices"] == ["bribe"] and o["bribee"]["cid"] in (M, O, W)
      and o["severity"] == max(THEFT_SEV, ASSAULT_SEV), str(o))

# ===========================================================================
# The snapshot, the menu, and the real gate
# ===========================================================================
je._set_case(conn, CASE, state="accused")
L_S = {**L, O: ROOM2, W: ROOM2, B: ROOM2}      # only M beside, case matter
ROSTER_S = [mA, mM, mO, mW, mB]
snap_A = ie._snapshot_context(conn, fort_id, mA, ROSTER_S, L_S, pid, NOW)
snap_B = ie._snapshot_context(conn, fort_id, mB, ROSTER_S,
                              {**L_S, B: ROOM}, pid, NOW)
check("S1 the snapshot carries the offer for the accused, not for a plain "
      "soul",
      (snap_A.get("bribe_offer") or {}).get("choices") == ["bribe"]
      and (snap_B.get("bribe_offer") or {}).get("choices") == [],
      f"{snap_A.get('bribe_offer')} {snap_B.get('bribe_offer')}")


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = None


class _Resp:
    def __init__(self, content):
        self.choices = [type("C", (), {"message": _Msg(content)})()]


SENT = []


class _FakeClient:
    def __init__(self, reply):
        outer = self
        self.reply = reply

        class _Comp:
            def create(self, **kw):
                SENT.append(kw.get("messages"))
                return _Resp(json.dumps(outer.reply))

        self.chat = type("Chat", (), {"completions": _Comp()})()


def decide(snap, reply):
    SENT.clear()
    return ie._decide_llm(_FakeClient(reply), dict(snap, letter=None))


try:
    d = decide(snap_A, {"intent": "brood"})
    _ut = SENT[-1][1]["content"]
    # Recast 2026-11-10 (prompt shortening): the line was reworded; pin its
    # CONCEPT: it names the bribee and the matter, says a taken bribe keeps it
    # out of court, and that a refusal costs regard and tells an officer.
    _bl = next((ln for ln in _ut.splitlines() if ln.startswith("- bribe:")), "")
    check("S2 the menu carries the bribe line for the accused: the bribee "
          "named, the matter, out of court if taken, worse regard and an "
          "officer who knows if refused",
          f"press coin on {M_n}" in _bl and "the theft" in _bl
          and "court" in _bl and "think worse of you" in _bl
          and "officer" in _bl, _ut[-700:])
    decide(snap_B, {"intent": "brood"})
    check("S3 a plain soul's menu names no bribe",
          "- bribe:" not in SENT[-1][1]["content"])
    d = decide(snap_A, {"intent": "bribe", "target": "Somebody Else"})
    check("G7 a decision naming bribe CROSSES the gate, and aims at the "
          "offer's bribee - never a name the model picked",
          d["intent"] == "bribe" and (d.get("target") or {}).get("cid") == M,
          str(d))
    d = decide(snap_B, {"intent": "bribe", "target": M_n})
    check("G8 a bribe she was not offered is demoted to brood",
          d["intent"] == "brood", str(d.get("intent")))
except Exception as exc:
    check("S _decide_llm ran", False, repr(exc))

# ===========================================================================
# X - the act
# ===========================================================================
ie._write_plan_note = lambda conn_, cid, text, now_min, kind="status": \
    NOTES.append((cid, text))


def band_at(t):
    """The band the engine will roll at minute t, reproduced from the same
    keyed inputs (a stability check as much as a finder)."""
    off = ie._bribe_offers(conn, mA, ROSTER, L_X, pid, t)
    actor = {"id": A, "name": A_n, "gold": gold_of(A)}
    r = rows("MATCH (c:Character {id: $id}) RETURN c.name, c.gold, "
             "c.visible_traits, c.hidden_traits", {"id": off["bribee"]["cid"]})[0]
    tgt = {"id": off["bribee"]["cid"], "name": r[0], "gold": int(r[1] or 0),
           "visible_traits": list(r[2] or []),
           "hidden_traits": list(r[3] or [])}
    amount = min(gold_of(A), 12 + 10 * off["severity"])
    tier = ch.attempt_verdict("bribery", off["stake"])["tier"]
    return ch.roll_challenge(
        conn, actor, tgt, "bribery", tier,
        ctx={"now_abs": t, "salt": off["key"], "bribe_amount": amount,
             "apply": False})["band"]


def find_t(want_ok):
    for k in range(1, 400):
        t = NOW + 15 * k
        b = band_at(t)
        if (b in ("success", "partial_success")) == want_ok:
            return t
    return None


def bribery_deeds(actor):
    return rows("MATCH (a:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
                "WHERE r.role = 'actor' AND d.kind = 'bribery' "
                "RETURN d.id ORDER BY d.id", {"a": actor})


def pressed(c, d):
    return deeds.is_pressed_by(conn, c, d)


def case_state():
    return je.case_of(conn, CASE)["state"]


def fresh_ctx():
    return ie._snapshot_context(conn, fort_id, mA, ROSTER, L_X, pid, NOW)


# -- the case, the accuser takes it -----------------------------------------
L_X = {**L, O: ROOM2, W: ROOM2, B: ROOM2}      # M alone beside her
set_gold(A, 300)
set_gold(M, 40)
je._set_case(conn, CASE, state="accused")
case_deed = je._deed_id_of(conn, je.case_of(conn, CASE))
if case_deed:
    deeds.learn(conn, M, case_deed, "saw", NOW, queue=False)
    deeds.set_pressed(conn, M, case_deed)
t_ok = find_t(True)
t_no = find_t(False)
check("X0 both a success and a failure exist in the keyed buckets",
      t_ok is not None and t_no is not None, f"{t_ok} {t_no}")
check("X0b the deterministic roll is stable: the same attempt rolls the same",
      band_at(t_ok) == band_at(t_ok) and band_at(t_no) == band_at(t_no))
ie._notes.pop(A, None)
NOTES.clear()
before_deeds = len(bribery_deeds(A))
EV = []
dec = {"intent": "bribe", "target": {"cid": M, "name": M_n}}
applied = ie._execute_bribe(conn, fort_id, fresh_ctx(), dec, "bribe", L_X,
                            pid, EV, t_ok)
paid = min(300, 12 + 10 * THEFT_SEV)
check("X1 a bribe taken moves min(purse, 12 + 10 * severity) pence",
      applied == "bribe:taken" and gold_of(A) == 300 - paid
      and gold_of(M) == 40 + paid, f"{applied} A={gold_of(A)} M={gold_of(M)}")
check("X2 ...the case LAPSES", case_state() == "lapsed", case_state())
check("X3 ...and the accuser's press is undone",
      (not case_deed) or not pressed(M, case_deed))
check("X4 ...and a bribe that WORKED records no deed",
      len(bribery_deeds(A)) == before_deeds)
check("X5 ...the chronicle line is the fixed narration",
      dec.get("doing") == f"{A_n} presses coin into {M_n}'s hand, "
                          "low-voiced.", str(dec.get("doing")))
check("X6 ...each side's plan note is the written text",
      (A, f"I put coin in {M_n}'s hand over the theft, and it was taken.")
      in NOTES
      and (M, f"{A_n} paid me to let the theft go.") in NOTES, str(NOTES))
_o7 = ie._bribe_offers(conn, mA, ROSTER, L_X, pid, t_ok + 10 * 1440)
check("X7 ...and it is never offered again over that matter",
      _o7["choices"] == [], str(_o7))

# -- the officer, refused ----------------------------------------------------
je._set_case(conn, CASE, state="accused")
ie._notes.pop(A, None)
L_X = {**L, M: ROOM2, W: ROOM2, B: ROOM2}      # the officer alone beside her
set_gold(A, 300)
set_gold(O, 40)
t_no = find_t(False)
NOTES.clear()
op0 = opinion_of(O, A)
before_deeds = len(bribery_deeds(A))
dec = {"intent": "bribe", "target": {"cid": O, "name": O_n}}
applied = ie._execute_bribe(conn, fort_id, fresh_ctx(), dec, "bribe", L_X,
                            pid, [], t_no)
check("X8 a bribe refused moves no coin",
      applied == "bribe:refused" and gold_of(A) == 300 and gold_of(O) == 40,
      f"{applied} A={gold_of(A)} O={gold_of(O)}")
check("X9 ...the bribee thinks the worse of her", opinion_of(O, A) < op0,
      f"{op0} -> {opinion_of(O, A)}")
check("X10 ...an officer bribed in vain records a BRIBERY deed",
      len(bribery_deeds(A)) == before_deeds + 1)
check("X11 ...the case stands", case_state() == "accused")
check("X12 ...the refusal notes are the written text",
      (A, f"I offered {O_n} coin over the theft, and was refused.") in NOTES
      and (O, f"{A_n} tried to buy me over the theft.") in NOTES, str(NOTES))
_o13 = ie._bribe_offers(conn, mA, ROSTER, L_X, pid, t_no + 60)
check("X13 ...and she is not offered the same bribee for a day",
      _o13["choices"] == [], str(_o13))

# -- the officer, taken: coin and nothing else -------------------------------
je._set_case(conn, CASE, state="accused")
ie._notes.pop(A, None)
set_gold(A, 300)
set_gold(O, 40)
t_ok = find_t(True)
applied = ie._execute_bribe(conn, fort_id, fresh_ctx(), dict(dec), "bribe",
                            L_X, pid, [], t_ok)
check("X14 an officer's taking: the coin moves and the case is untouched",
      applied == "bribe:taken" and gold_of(O) == 40 + paid
      and case_state() == "accused", f"{applied} {case_state()}")

# -- the witness, taken then refused -----------------------------------------
je._set_case(conn, CASE, state="lapsed")
ie._notes.pop(A, None)
L_X = {**L, M: ROOM2, O: ROOM2, B: ROOM2}      # only the witness beside her
set_gold(A, 300)
set_gold(W, 40)
ie._notes.setdefault(W, {})["deed_witness"] = [
    {"deed_id": DEED, "minute": NOW, "tries": 0}]
t_ok = find_t(True)
t_no = find_t(False)
before_deeds = len(bribery_deeds(A))
NOTES.clear()
dec = {"intent": "bribe", "target": {"cid": W, "name": W_n}}
applied = ie._execute_bribe(conn, fort_id, fresh_ctx(), dec, "bribe", L_X,
                            pid, [], t_ok)
paid_w = min(300, 12 + 10 * ASSAULT_SEV)
check("X15 a witness bribed: the coin moves, they do not press, the witness "
      "turn waiting in their note is dropped, and no deed is recorded",
      applied == "bribe:taken" and gold_of(W) == 40 + paid_w
      and not pressed(W, DEED)
      and not ie._notes[W].get("deed_witness")
      and len(bribery_deeds(A)) == before_deeds,
      f"{applied} W={gold_of(W)} pressed={pressed(W, DEED)}")
ie._notes.pop(A, None)
set_gold(A, 300)
set_gold(W, 40)
t_no = find_t(False)
applied = ie._execute_bribe(conn, fort_id, fresh_ctx(), dict(dec), "bribe",
                            L_X, pid, [], t_no)
check("X16 a witness refused: no coin moves, and they PRESS at once",
      applied == "bribe:refused" and gold_of(A) == 300 and gold_of(W) == 40
      and pressed(W, DEED), f"{applied} pressed={pressed(W, DEED)}")
check("X17 ...a witness who is no officer records no bribery deed",
      len(bribery_deeds(A)) == before_deeds)

# -- the gate under _execute: not on offer now -> brood ----------------------
ie._notes.pop(A, None)
set_gold(A, 5)
applied = ie._execute_bribe(conn, fort_id, fresh_ctx(), {"intent": "bribe"},
                            "bribe", L_X, pid, [], NOW + 20 * 1440)
check("X18 an intent no longer on offer when it executes broods",
      applied == "brood", applied)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
