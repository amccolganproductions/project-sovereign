"""
romance_loop_probe.py - bf1107 U1: the romantic idle lanes' day cap and orientation fence, the
blackmail company guard, and the lead/door/challenge fixes that rode with them.

  L  B-LOOP-2 (user 11-06: "NPCs would try and sleep together 5 times in the same day ... remove the
     option from their prompt if they've already done it that day"): once a game DAY per (act, person),
     read from the PERSISTED decision ledger; a demoted turn does not count; tomorrow is a new day; the
     lord is a person too (a seek_intimacy at him is rewritten to seek_person but the ledger keeps
     what she meant)
  O  B-LOOP-3: orientation (virtues.orientation_ok) bars flirt / seek_intimacy / begin_courtship at a
     target the actor's sexuality excludes; and the choices are left out of her offers when no one is left
  B  E-IDLE-3: the NPC-vs-NPC blackmail company guard
  S  source pins: D-DOOR-4 (no challenge roll on a walk's start), E-IDLE-2 (lord crossed first),
     D-DOOR-3 (the press is ledgered with the model's reasoning, 'door_react' stays routine)

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe romance_loop_probe
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main as m  # noqa: E402  - boots the world copy exactly as uvicorn would

from db import decisions, door_engine, drama_engine as de, idle_engine as ie  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = m.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id LIMIT 1")
pid = pid[0][0] if pid else None
decisions.ensure_schema(conn)
now = de.now_abs(conn)

pool = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
            "AND c.gender IS NOT NULL RETURN c.id, c.name, c.gender ORDER BY c.id LIMIT 400")
from db import ages as _ages, contact_engine as _ce  # noqa: E402
_got = _ce.ages_of(conn, [r[0] for r in pool])
pool = [r for r in pool if _got.get(r[0]) is not None and not _ages.is_romance_minor(_got[r[0]])]
genders = sorted({r[2] for r in pool})
check("0 the world has two genders to tell apart", len(genders) >= 2, str(genders))
g_a, g_b = genders[0], genders[1]
same = [r for r in pool if r[2] == g_a]
other = [r for r in pool if r[2] == g_b]
actor, same_t, other_t, other_t2 = same[0], same[1], other[0], other[1]


def entry(r):
    return {"cid": r[0], "name": r[1]}


def set_sex(cid, val):
    conn.execute("MATCH (c:Character {id: $id}) SET c.sexuality = $s", {"id": cid, "s": val})


# ---- O: orientation ----------------------------------------------------------------------
set_sex(actor[0], "Heterosexual")
why = ie._romance_refusal(conn, actor[0], "flirt", entry(same_t), pid, now)
check("O1 a heterosexual's flirt at her own sex is refused", bool(why), str(why))
check("O2 ... and the other sex is open", ie._romance_refusal(conn, actor[0], "flirt", entry(other_t), pid, now) is None)
check("O3 begin_courtship is fenced too",
      bool(ie._romance_refusal(conn, actor[0], "begin_courtship", entry(same_t), pid, now)))
set_sex(actor[0], "Homosexual")
check("O4 a homosexual's seek_intimacy at the other sex is refused",
      bool(ie._romance_refusal(conn, actor[0], "seek_intimacy", entry(other_t), pid, now)))
check("O5 ... her own sex is open", ie._romance_refusal(conn, actor[0], "seek_intimacy", entry(same_t), pid, now) is None)
set_sex(actor[0], "Asexual")
check("O6 an asexual is refused everyone",
      bool(ie._romance_refusal(conn, actor[0], "flirt", entry(other_t), pid, now)))
set_sex(actor[0], "Bisexual")
check("O7 a bisexual is refused no one",
      ie._romance_refusal(conn, actor[0], "flirt", entry(same_t), pid, now) is None
      and ie._romance_refusal(conn, actor[0], "flirt", entry(other_t), pid, now) is None)

# ---- L: the day cap ----------------------------------------------------------------------
a = actor[0]
check("L0 nothing tried yet", not ie._tried_today(conn, a, "flirt", now))
ie._ledger(conn, a, "flirted", {"with": other_t[1], "outcome": "flirt scene"}, now_min=now)
check("L1 a flirt made today is refused again",
      ie._romance_refusal(conn, a, "flirt", entry(other_t), pid, now) == "already made today")
check("L2 ... the same act at someone else is open",
      ie._romance_refusal(conn, a, "flirt", entry(other_t2), pid, now) is None)
check("L3 ... another act at the same person is open",
      ie._romance_refusal(conn, a, "seek_intimacy", entry(other_t), pid, now) is None)
check("L4 tomorrow is a new day",
      ie._romance_refusal(conn, a, "flirt", entry(other_t), pid, now + 1440) is None)
ie._ledger(conn, a, "sought_intimacy", {"with": other_t2[1], "outcome": "did not come to pass"}, now_min=now)
check("L5 a DEMOTED seek does not count",
      ie._romance_refusal(conn, a, "seek_intimacy", entry(other_t2), pid, now) is None)
ie._ledger(conn, a, "sought_intimacy", {"with": other_t2[1], "outcome": "seek_intimacy - asked"}, now_min=now)
check("L6 ... a real one does",
      ie._romance_refusal(conn, a, "seek_intimacy", entry(other_t2), pid, now) == "already made today")

# the lord: seek_intimacy at him is rewritten to seek_person; the ledger must keep what she meant
dec = {"romance": "seek_intimacy", "reasoning": "I want him.", "target": {"is_player": True}}
ie._ledger_turn(conn, a, "seek_person", "seek_person", {"is_player": True, "name": "x"},
                "seek:begin", dec, now)
check("L7 the ledger keeps a seek_intimacy at the lord as sought_intimacy",
      "the lord" in ie._tried_today(conn, a, "seek_intimacy", now))
check("L8 ... and the lord is refused a second time today",
      ie._romance_refusal(conn, a, "seek_intimacy", {"is_player": True, "name": "x"}, pid, now)
      == "already made today")
check("L9 a plain seek_person is not mistaken for it",
      not ie._tried_today(conn, other_t[0], "seek_intimacy", now))

# ---- O/L: the offers ---------------------------------------------------------------------
member = {"cid": a}
ctx = {"co_present": [entry(other_t)], "people": [], "people_afar": [], "friends": []}
set_sex(a, "Bisexual")
nf, ns = ie._romance_offers(conn, member, ctx, pid, now)
check("F1 flirted-today the only one beside her: flirt is dropped", nf is True, str((nf, ns)))
ctx2 = {"co_present": [entry(other_t2)], "people": [], "people_afar": [], "friends": []}
nf2, ns2 = ie._romance_offers(conn, member, ctx2, pid, now)
check("F2 sought-today the only one named: seek_intimacy is dropped", ns2 is True, str((nf2, ns2)))
ctx3 = {"co_present": [entry(other_t2), entry(same_t)], "people": [], "people_afar": [], "friends": []}
nf3, ns3 = ie._romance_offers(conn, member, ctx3, pid, now)
check("F3 someone untried beside her keeps both on offer", (nf3, ns3) == (False, False), str((nf3, ns3)))
set_sex(a, "Asexual")
check("F4 an asexual is offered neither seek_intimacy nor a flirt",
      ie._romance_offers(conn, member, ctx3, pid, now) == (True, True))
nf5, ns5 = ie._romance_offers(conn, member, {"co_present": []}, pid, now)
check("F5 alone, the flirt goes; no names leaves seek_intimacy as it was", (nf5, ns5) == (True, False))
from db import idle_render  # noqa: E402
base = {"age": 30, "sex": "Female", "traits": [], "room": "r", "co_present": [], "name": "T"}
try:
    txt = "\n".join(idle_render._tail({**base, "no_flirt": True, "no_seek_intimacy": True}, "", "", ""))
    txt2 = "\n".join(idle_render._tail(dict(base), "", "", ""))
    check("F6 idle_render drops both when flagged and offers both when not",
          "- seek_intimacy" not in txt and "- flirt" not in txt
          and "- seek_intimacy" in txt2 and "- flirt" in txt2, "")
except Exception as exc:
    check("F6 idle_render._tail callable", False, repr(exc))

# ---- B: blackmail company guard ----------------------------------------------------------
room = "room_x"
alone = {"A": room, "B": room}
crowd = {"A": room, "B": room, "C": room}
elsewhere = {"A": room, "B": room, "C": "room_y"}
check("B1 blackmail with a third soul in the room is thwarted",
      ie._blackmail_has_ears(conn, "A", "B", "blackmail", {}, room, crowd, now) is True)
check("B2 ... alone it opens", ie._blackmail_has_ears(conn, "A", "B", "blackmail", {}, room, alone, now) is False)
check("B3 ... a soul in another room is no ear",
      ie._blackmail_has_ears(conn, "A", "B", "blackmail", {}, room, elsewhere, now) is False)
check("B4 ... another tone is not touched",
      ie._blackmail_has_ears(conn, "A", "B", "errand", {}, room, crowd, now) is False)

# ---- S: source pins ----------------------------------------------------------------------
src = inspect.getsource(ie)
check("S1 D-DOOR-4: a walk's start rolls no challenge",
      '_ap.startswith(("follow:", "goto:"))' in src and "seek:found" in src)
check("S2 E-IDLE-2: the lord who crossed first still owns his step", "p_room in (my_room, step)" in src)
check("S3 D-DOOR-3: the press is ledgered", "broke_in_on_the_lord" in inspect.getsource(door_engine))
check("S4 'door_react' stays routine in the idle ledger", "door_react" in ie._LEDGER_ROUTINE)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
