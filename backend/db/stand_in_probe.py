"""
stand_in_probe.py - the stand-in while the lord is away (visits & letters D2/R5, 11-05).

While the lord is away from his seat a stand-in (the regent when there is one, else
arrivals.resolve_hall_receiver's choice) does ROUTINE work only:

  A. stand_in names resolve_hall_receiver's receiver when he is away; None at home.
  B. routine_kind: the exact allowlist; no building, tax, hire, loan, ARMED kind.
  C. council_recs.add: a routine carried motion is enacted by the stand-in (decreed_by);
     a big one (start_work, a prisoner's fate) stays PENDING advice; at home neither is
     enacted; the chair's minutes letter (council_cover.send) carries the big one.
  D. moot: judge_of is the stand-in away, the ruler at home; big_case defers a severe crime,
     a noble, a prisoner and the lord's kin; a petty case against a commoner is routine.
  E. petitions: they roll at home while he is away; NO petition letter is made and nothing is
     held for the host castle; a routine one is settled by the stand-in; a lord-only one is
     held and its lapse clock frozen.
  F. back home the stand-in's decisions are told once (a letter FROM the stand-in, facts only).
  G. a minor lord's regent is the stand-in too (reason 'minor').

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe stand_in_probe
"""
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

import move_engine  # noqa: E402
from db import (arrivals, bearer, council_absent, council_cover, council_recs,  # noqa: E402
                matters, moot_session, petitions, post_engine, regency, span_engine, word)
from db import drama_engine as de  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import justice_model as jm  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = m.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = m.conn
pid = span_engine.player_id(conn)
home = post_engine.place_of_char(conn, pid)
check("S0 the lord has a home fort", bool(pid and home), f"{pid} {home}")
tid = matters.council_title_id(conn, pid)
check("S1 he has a council title", bool(tid), str(tid))

host = None
for (f,) in rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id"):
    if f != home:
        host = f
        break
check("S2 there is another castle", bool(host), str(host))


def _go(fort):
    move_engine.place_player(fort, clear_pose=False, reason="stand_in_probe")


# --- A. who stands in -------------------------------------------------------------
_go(home)
check("A0 at home there is no stand-in", regency.stand_in(conn) is None,
      str(regency.stand_in(conn)))
check("A0b at home he is not away", not regency.lord_away(conn, pid))
_go(host)
check("A1 away he is away", regency.lord_away(conn, pid))
want = (arrivals.resolve_hall_receiver(conn, word.seat_of(conn, pid), de.now_abs(conn))
        or {}).get("receiver_cid") or ""
si = regency.stand_in(conn)
check("A2 the stand-in is resolve_hall_receiver's choice", bool(si) and si["cid"] == want
      and si["reason"] == "away", f"{si} want {want}")
check("A3 the stand-in is not the lord", bool(si) and si["cid"] != pid)
SI = (si or {}).get("cid")

# --- B. the allowlist --------------------------------------------------------------
routine = [k for k in matters.DELEGABLE_KINDS if regency.routine_kind(k)]
check("B1 routine kinds are exactly the allowlist",
      set(routine) == set(regency.STAND_IN_ROUTINE), str(routine))
forbidden = ("start_work", "build_walls", "abandon_work", "take_loan", "set_tax", "tallage",
             "set_policy", "raise_retinue", "sponsor_train", "escort_train", "ask_licence")
check("B2 no building, tax, loan, hire or licence is routine",
      not any(regency.routine_kind(k) for k in forbidden))
check("B3 no ARMED kind is routine", not any(regency.routine_kind(k) for k in matters.ARMED_KINDS))
check("B4 an unknown or empty kind is not routine",
      not regency.routine_kind("") and not regency.routine_kind("declare_war"))


# --- C. the council -----------------------------------------------------------------
def _rec(key, kind, line):
    return {"key": key, "matter_id": key, "verdict": "carried",
            "motion": {"kind": kind, "args": {}, "line": line}, "item_line": line,
            "votes": {}, "tally": {"for": 3, "against": 0, "abstain": 0},
            "seated": [SI] if SI else [], "chair_id": SI or "", "sat_abs": int(de.now_abs(conn)),
            "status": "pending", "by": "mechanical"}


r_routine = council_recs.add(conn, tid, _rec("probe:routine", "audit", "audit the stores"))
check("C1 a routine motion is dealt with by the stand-in",
      bool(r_routine) and r_routine["status"] != "pending"
      and r_routine.get("decreed_by") == SI, str(r_routine and (r_routine["status"], r_routine.get("decreed_by"))))
r_big = council_recs.add(conn, tid, _rec("probe:big", "start_work", "raise a new hall"))
check("C2 a big motion (a building) stays advised, pending",
      bool(r_big) and r_big["status"] == "pending" and not r_big.get("decreed_by")
      and not r_big.get("applied"), str(r_big and (r_big["status"], r_big.get("decreed_by"))))
r_fate = council_recs.add(conn, tid, _rec("probe:fate", "prisoner_fate", "hang the prisoner"))
check("C3 an ARMED motion (a prisoner's fate) stays advised, pending",
      bool(r_fate) and r_fate["status"] == "pending" and not r_fate.get("applied"))
facts = council_absent.letter_facts(conn, {"ev_id": "probe", "chair_id": SI or "",
                                           "seated": [SI] if SI else [], "room_id": "",
                                           "title_id": tid, "keys": ["probe:big"],
                                           "started_abs": None,
                                           "rose_abs": int(de.now_abs(conn))})
lid = council_cover.send(conn, None, facts, SI, pid)
letter = post_engine.load_letter(conn, lid) if lid else None
check("C4 the chair's minutes letter to the lord carries the big motion",
      bool(letter) and letter.get("recipient_cid") == pid
      and any(it.get("kind") == "start_work" for it in facts.get("items") or []), str(lid))
_go(home)
r_home = council_recs.add(conn, tid, _rec("probe:home", "audit", "audit at home"))
check("C5 at home the same routine motion is NOT enacted (the lord seals it)",
      bool(r_home) and r_home["status"] == "pending" and not r_home.get("decreed_by"),
      str(r_home and r_home["status"]))
_go(host)

# --- D. the moot ---------------------------------------------------------------------
seat_fort = word.seat_of(conn, pid)
check("D1 away, judge_of is the stand-in",
      moot_session.judge_of(conn, seat_fort) == SI, str(moot_session.judge_of(conn, seat_fort)))
_go(home)
check("D2 at home, judge_of is not the stand-in",
      moot_session.judge_of(conn, seat_fort) != SI or SI == pid)
_go(host)
severe = next((k for k in jm.CRIMES if jm.classify(k)["severity"] >= jm.CHANCELLOR_FORWARD_SEVERITY), None) \
    if hasattr(jm, "CRIMES") else None
petty = next((k for k in getattr(jm, "CRIMES", {}) if jm.classify(k)["severity"] < jm.CHANCELLOR_FORWARD_SEVERITY), None) \
    if hasattr(jm, "CRIMES") else None
check("D3 the model names a severe and a petty crime", bool(severe and petty), f"{severe} {petty}")
commoner = None
for (cid,) in rows("MATCH (c:Character) WHERE coalesce(c.is_dead,false) = false "
                   "AND coalesce(c.is_noble,false) = false AND coalesce(c.council_of,'') = '' "
                   "RETURN c.id ORDER BY c.id LIMIT 60"):
    if cid == pid:
        continue
    case = {"crime": petty, "accused_id": cid}
    if not regency.big_case(conn, case, pid) and not rows(
            "MATCH (a:Character {id: $a})-[:MARRIED_TO|IS_PARENT_OF]-(b:Character {id: $b}) RETURN 1 LIMIT 1",
            {"a": cid, "b": pid}):
        commoner = cid
        break
check("D4 a petty case against a commoner is routine (the stand-in judges)", bool(commoner))
check("D5 a severe crime is big", bool(severe) and regency.big_case(
    conn, {"crime": severe, "accused_id": commoner}, pid))
noble = (rows("MATCH (c:Character) WHERE coalesce(c.is_noble,false) = true AND c.id <> $p "
              "RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid}) or [[None]])[0][0]
check("D6 a petty case against a noble is big",
      bool(noble) and regency.big_case(conn, {"crime": petty, "accused_id": noble}, pid))
kin = (rows("MATCH (a:Character {id: $p})-[:IS_PARENT_OF|MARRIED_TO]-(b:Character) "
            "RETURN b.id LIMIT 1", {"p": pid}) or [[None]])[0][0]
check("D7 a petty case against the lord's kin is big",
      (not kin) or regency.big_case(conn, {"crime": petty, "accused_id": kin}, pid), str(kin))

# --- E. petitions ----------------------------------------------------------------------
d_ord = int(de.now_abs(conn)) // 1440
pool = [c for (c,) in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead,false) = false AND c.id <> $p "
    "AND coalesce(c.is_noble,false) = false AND coalesce(c.council_of,'') = '' "
    "RETURN c.id ORDER BY c.id LIMIT 12", {"p": pid}) if c != SI]
check("E0 two petitioners exist", len(pool) >= 2)
if len(pool) >= 2:
    c_routine, c_lord = pool[0], pool[1]
    letters_before = len(rows("MATCH (n) WHERE label(n) = 'LetterNode' RETURN n.id")) \
        if False else 0
    p1 = petitions.open_petition(conn, "advancement", c_routine, d_ord - 2, pid=pid, check=False)
    p2 = petitions.open_petition(conn, "officer", c_lord, d_ord - 30, pid=pid, check=False,
                                 ask="a seat")
    check("E1 away: petitions mint (they roll at home)", bool(p1 and p2))
    check("E2 away: NO petition letter is made or held for the host castle",
          bool(p1 and p2) and not p1.get("letter") and not p2.get("letter")
          and not bearer.is_held(conn, p1["id"]) and not bearer.is_held(conn, p2["id"]),
          str((p1 or {}).get("letter")) + str((p2 or {}).get("letter")))
    asked_before = int(p2["asked_day"])
    petitions.daily(conn, d_ord)
    left = {p["id"]: p for p in petitions.open_petitions(conn)}
    check("E3 the routine petition was settled by the stand-in at home",
          bool(p1) and p1["id"] not in left)
    check("E4 the lord-only petition is held (not lapsed)",
          bool(p2) and p2["id"] in left)
    check("E5 its lapse clock is frozen (start moved a day on)",
          bool(p2) and p2["id"] in left and int(left[p2["id"]]["asked_day"]) == asked_before + 1,
          str(left.get(p2["id"] if p2 else "", {}).get("asked_day")))
    check("E6 the stand-in kept a record of the settled petition",
          any(x["cid"] == SI and "petition" in x["line"] for x in regency.pending_decisions(conn)),
          str(regency.pending_decisions(conn)))
    # E7 (11-05 fix): a lord riding abroad does not see his HOME's petitions on his docket
    away_rows = matters._adapt_petitions(conn, pid, {"title_id": tid})
    check("E7 away: no home petition is on his docket (nobody carried them to him)",
          not away_rows, str([(r.get("ref") or {}).get("petition_id") for r in away_rows]))
    # --- F. back home
    _go(home)
    check("F0 at home the digest waits no longer", not regency.lord_away(conn, pid))
    # under NO_LLM the post folds a draft into its marker body at once; the facts are the
    # draft's, so look at them with the drafter lane on (nothing writes it in a probe)
    _real_no_llm = post_engine.no_llm
    post_engine.no_llm = lambda: False
    try:
        lid = regency.tell_return(conn)
    finally:
        post_engine.no_llm = _real_no_llm
    dl = post_engine.load_letter(conn, lid) if lid else None
    facts_ = list(((dl or {}).get("draft") or {}).get("facts") or [])
    check("F1 on return the stand-in's decisions go to the lord as one letter",
          bool(lid) and any("petition" in f for f in facts_), f"{lid} {facts_}")
    check("F2 the letter is FROM the stand-in to the lord",
          bool(dl) and dl.get("sender_cid") == SI and dl.get("recipient_cid") == pid)
    check("F3 told once: the record is empty and a second call sends nothing",
          not regency.pending_decisions(conn) and regency.tell_return(conn) is None)
    petitions.daily(conn, d_ord)       # his clock was held a day: 29 of 30 days are run
    after = {p["id"] for p in petitions.open_petitions(conn)}
    check("F4 at home the lord-only petition is still his (not settled by anyone)",
          bool(p2) and p2["id"] in after)
    home_rows = matters._adapt_petitions(conn, pid, {"title_id": tid})
    check("F5 home again, the petition held for him appears on his docket",
          any((r.get("ref") or {}).get("petition_id") == (p2 or {}).get("id") for r in home_rows),
          str([(r.get("ref") or {}).get("petition_id") for r in home_rows]))

# --- G. a minor lord's regent ------------------------------------------------------------
_go(home)
dob = rows("MATCH (c:Character {id: $p}) RETURN c.dob", {"p": pid})[0][0]
today = regency._today(conn)
import datetime  # noqa: E402
conn.execute("MATCH (c:Character {id: $p}) SET c.dob = $d",
             {"p": pid, "d": datetime.date(today.year - 10, 1, 1)})
reg = regency.regent_of(conn, pid)
s2 = regency.stand_in(conn)
check("G1 a minor lord's stand-in is his regent (reason 'minor')",
      (not reg) or (bool(s2) and s2["cid"] == reg["regent_cid"] and s2["reason"] == "minor"),
      f"{reg} {s2}")
conn.execute("MATCH (c:Character {id: $p}) SET c.dob = $d", {"p": pid, "d": dob})

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
sys.exit(1 if FAILED else 0)
