"""
Lord bribe probe - the lord's TAKEN bribe does what an NPC's does
(seek-trail, 2026-10-12).

parley_turn._run_challenge (trade_side_effects, ctype bribery) moves the coin
on success or partial_success and then calls parley_turn._lord_bribe_effects,
which picks the matter the bribee holds over the lord the way
idle_engine._bribe_offers does (gravest first) and applies _execute_bribe's
effects: an accuser takes it -> the case lapses and his press is undone; an
unpressed witness takes it -> the witness turn waiting in his note is dropped;
an officer only -> coin only. A taken bribe records NO deed; a FAILED one to an
officer is still the old bribery deed.
  A  the lord accused, the accuser bribed
  B  the lord's deed seen by an unpressed witness
  C  an officer only
  D  failure: the old behaviour (officer deed, nothing else)

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lord_bribe_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import parley_turn as pt            # noqa: E402
from db import challenge as ch      # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import deeds                # noqa: E402
from db import drama_engine as de   # noqa: E402
from db import idle_engine as ie    # noqa: E402
from db import justice_engine as je  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
souls = [(r[0], r[1]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL RETURN c.id, c.name ORDER BY c.id LIMIT 40")]
(M, M_n), (O, O_n), (W, W_n), (B, B_n) = souls[:4]

from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
NOW = de.now_abs(conn)
ROOM = main.character_locations.get(pid) or "room_x"

ca.is_officer = lambda conn_, t: (
    (t.get("id") if isinstance(t, dict) else t) == O)
NOTES = []
ie._write_plan_note = lambda conn_, cid, text, now_min, kind="status": \
    NOTES.append((cid, text))


def set_gold(cid, g):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gold = $g",
                 {"id": cid, "g": int(g)})


def gold_of(cid):
    return int(rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.gold, 0)",
                    {"id": cid})[0][0])


def bribery_deeds(actor):
    return rows("MATCH (a:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
                "WHERE r.role = 'actor' AND d.kind = 'bribery' "
                "RETURN d.id ORDER BY d.id", {"a": actor})


class _StubSess:
    def __init__(self):
        self.challenge_rolls = {}
        self.members = set()


class _M:
    character_moods = {}
    character_locations = {pid: ROOM, M: ROOM, O: ROOM, W: ROOM, B: ROOM}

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


def bribe(target_id, target_name, band, amount=40, roles=None):
    _orig = ch.roll_challenge
    ch.roll_challenge = _rigged(band)
    try:
        pt._run_challenge(
            _M, conn, None, {"id": pid, "name": pname, "gold": gold_of(pid)},
            {"id": target_id, "name": target_name, "roles": roles or [],
             "gold": gold_of(target_id)},
            "for your trouble", trade_side_effects=True, tag="probe",
            sess=_StubSess(),
            attempt={"ctype": "bribery", "stake": "favour",
                     "amount": amount})
    finally:
        ch.roll_challenge = _orig


set_gold(pid, 1000)
for c in (M, O, W, B):
    set_gold(c, 40)

# ---------------------------------------------------------------- A
print("\nA. the lord accused, the accuser bribed")
DEED_A = deeds.record(conn, "theft", pid, victim_id=M, place_id=ROOM,
                      minute=NOW, witnesses=[M])
CASE = je.mint_case(conn, "ev_lord_bribe_1", "theft", pid, accuser_id=M,
                    victim_id=M, fort_id=fort_id, minted_minute=NOW,
                    state="accused", deed_id=DEED_A)
deeds.set_pressed(conn, M, DEED_A)
NOTES.clear()
n0 = len(bribery_deeds(pid))
bribe(M, M_n, "success")
check("A1 coin moved", gold_of(pid) == 960 and gold_of(M) == 80,
      f"{gold_of(pid)} {gold_of(M)}")
check("A2 the case lapsed", je.case_of(conn, CASE)["state"] == "lapsed",
      str(je.case_of(conn, CASE)["state"]))
check("A3 the accuser's press is undone",
      not deeds.is_pressed_by(conn, M, DEED_A))
check("A4 no deed recorded", len(bribery_deeds(pid)) == n0)
check("A5 the bribee's plan note is the NPC lane's text",
      (M, f"{pname} paid me to let the theft go.") in NOTES, str(NOTES))

# ---------------------------------------------------------------- B
print("\nB. the lord's deed seen by an unpressed witness")
DEED_B = deeds.record(conn, "assault", pid, victim_id=B, place_id=ROOM,
                      minute=NOW, witnesses=[W])
ie._notes.setdefault(W, {})["deed_witness"] = [
    {"deed_id": DEED_B, "minute": NOW, "tries": 0},
    {"deed_id": "other_deed", "minute": NOW, "tries": 0}]
NOTES.clear()
bribe(W, W_n, "partial_success")
q = ie._notes[W].get("deed_witness") or []
check("B1 coin moved (partial success counts as taken)",
      gold_of(W) == 80, str(gold_of(W)))
check("B2 the witness turn is dropped, another's kept",
      [e["deed_id"] for e in q] == ["other_deed"], str(q))
check("B3 the witness has not pressed",
      not deeds.is_pressed_by(conn, W, DEED_B))
check("B4 no deed recorded", len(bribery_deeds(pid)) == n0)
check("B5 plan note", (W, f"{pname} paid me to let the assault go.") in NOTES,
      str(NOTES))

# ---------------------------------------------------------------- C
print("\nC. an officer only")
je._set_case(conn, CASE, state="accused")
NOTES.clear()
bribe(O, O_n, "success", roles=["Guard"])
check("C1 coin moved", gold_of(O) == 80, str(gold_of(O)))
check("C2 the case is untouched (accuser is not the officer... it is "
      "still open against him)",
      je.case_of(conn, CASE)["state"] == "accused")
check("C3 no deed recorded", len(bribery_deeds(pid)) == n0)

# ---------------------------------------------------------------- D
print("\nD. failure: the old behaviour")
g0, w0 = gold_of(pid), gold_of(M)
bribe(M, M_n, "full_failure")
check("D1 no coin moves, the case stands",
      gold_of(pid) == g0 and gold_of(M) == w0
      and je.case_of(conn, CASE)["state"] == "accused")
bribe(O, O_n, "full_failure", roles=["Guard"])
check("D2 a failed bribe to an officer is the bribery deed",
      len(bribery_deeds(pid)) == n0 + 1, str(bribery_deeds(pid)))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
